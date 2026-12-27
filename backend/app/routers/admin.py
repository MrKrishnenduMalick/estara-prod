"""The agent's current instructions and limits, answers to common questions, audit log, demo
reset, health and the scheduler's door."""

from __future__ import annotations

import hmac
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app import workspace
from app.audit import record
from app.auth import CurrentUser, client_ip, require
from app.db import get_db
from app.dograh import contract
from app.models import AuditLog, Setting, ToolCall
from app.settings import get_settings
from app.visits import service as visits
from app.voice.prompt import PROMPT_VERSION, first_message, system_prompt

router = APIRouter(prefix="/api", tags=["admin"])
Db = Annotated[AsyncSession, Depends(get_db)]


@router.get("/agent")
async def agent(db: Db, _: Annotated[CurrentUser, Depends(require("agent.read"))]) -> dict:
    s = get_settings()
    usage = (
        await db.execute(
            select(
                ToolCall.tool_name,
                func.count(),
                func.avg(ToolCall.duration_ms),
                func.count().filter(ToolCall.ok.is_(False)),
            )
            .where(ToolCall.tool_name.in_(contract.TOOLS))
            .group_by(ToolCall.tool_name)
        )
    ).all()
    return {
        "name": workspace.agent_name(),
        "company": workspace.company_name(),
        "prompt_version": PROMPT_VERSION,
        "first_message": first_message(),
        "system_prompt": system_prompt(),
        "limits": {
            "offer_handover_after_seconds": s.handover_offer_seconds,
            "max_call_seconds": s.max_call_seconds,
            "tool_timeout_seconds": s.tool_timeout_seconds,
        },
        "tools": [
            {
                "name": n,
                "description": d,
                "writes": n in contract.WRITES,
                "parameters": contract.parameters(n),
            }
            for n, (_m, d, _s) in contract.TOOLS.items()
        ],
        "tool_usage": [
            {"tool": n, "calls": c, "avg_ms": int(a or 0), "errors": int(e or 0)}
            for n, c, a, e in usage
        ],
    }


class SettingIn(BaseModel):
    value: Any


EDITABLE = {"faqs", "visit_rules", "business_hours", "company_profile"}


@router.get("/settings")
async def get_settings_route(
    db: Db, _: Annotated[CurrentUser, Depends(require("agent.read"))]
) -> dict:
    rows = {r.key: r.value for r in await db.scalars(select(Setting))}
    return {
        "values": rows,
        "editable": sorted(EDITABLE),
        "environment": {
            "company_name": workspace.company_name(),
            "agent_name": workspace.agent_name(),
            "demo_mode": workspace.is_demo(),
        },
    }


@router.put("/settings/{key}")
async def put_setting(
    key: str,
    body: SettingIn,
    db: Db,
    user: Annotated[CurrentUser, Depends(require("settings.manage"))],
) -> dict:
    if key not in EDITABLE:
        raise HTTPException(404, "This setting cannot be edited here")
    if key == "faqs" and not (
        isinstance(body.value, list)
        and all(isinstance(f, dict) and f.get("q") and f.get("a") for f in body.value)
    ):
        raise HTTPException(422, "FAQs must be a list of {q, a}")
    if key == "visit_rules":
        try:
            body.value = visits.check_rules(body.value)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
    row = await db.get(Setting, key)
    if row is None:
        db.add(Setting(key=key, value=body.value))
    else:
        row.value = body.value
    if key == "visit_rules":
        await db.flush()
        await visits.rules_changed(db)
    await record(db, user.member, "settings.update", entity="setting", entity_id=key)
    await db.commit()
    return {"ok": True}


@router.get("/audit")
async def audit(
    db: Db,
    _: Annotated[CurrentUser, Depends(require("audit.read"))],
    limit: int = 100,
    action: str | None = None,
    before: datetime | None = None,
) -> list[dict]:
    q = select(AuditLog)
    if action:
        q = q.where(AuditLog.action.startswith(action))
    if before:
        q = q.where(AuditLog.created_at < before)
    rows = await db.scalars(q.order_by(AuditLog.created_at.desc()).limit(min(limit, 500)))
    return [
        {
            "at": a.created_at.isoformat(),
            "actor": a.actor_label,
            "action": a.action,
            "entity": a.entity,
            "entity_id": a.entity_id,
            "detail": a.detail,
            "ip": a.ip,
        }
        for a in rows
    ]


@router.post("/demo/reset")
async def demo_reset(
    request: Request, db: Db, user: Annotated[CurrentUser, Depends(require("demo.reset"))]
) -> dict:
    if not workspace.is_demo():
        raise HTTPException(409, "Only a demo workspace can be reset")
    from app.demo import seed

    await record(db, user.member, "demo.reset", ip=client_ip(request))
    await db.commit()
    return await seed.reset_demo()


# ---------------------------------------------------------------- health and scheduler


health = APIRouter(prefix="/api", tags=["health"])


@health.get("/health/live")
async def live() -> dict[str, str]:
    return {"status": "ok"}


@health.get("/health")
async def health_route(db: Db) -> dict[str, Any]:
    from app import dbguard

    try:
        rev = await db.scalar(text("select version_num from alembic_version"))
        safe = not await dbguard.problems(db)
        db_ok = "ok"
    except Exception:
        rev, db_ok, safe = None, "error", False
    return {
        "status": "ok" if db_ok == "ok" and safe else "degraded",
        "database": db_ok,
        "restricted_role": safe,
        "migration": rev,
    }


def _internal(request: Request) -> None:
    secret = get_settings().internal_secret
    got = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    # An empty INTERNAL_SECRET= line means "not set", never "no secret needed".
    if not secret or not hmac.compare_digest(got.encode(), secret.get_secret_value().encode()):
        raise HTTPException(401, "Bad internal secret")


@health.post("/internal/work", dependencies=[Depends(_internal)])
async def work() -> dict[str, Any]:
    """One worker round, for hosts that can call an address on a schedule but not keep a
    second process running."""
    from app.worker import round_

    out = await round_()
    return {"ok": True, "workspaces": 0 if "skipped" in out else len(out)}
