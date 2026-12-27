"""Integrations: one list of services, each with its settings, state and test."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import secretbox, tokens, workspace
from app.audit import record
from app.auth import CurrentUser, client_ip, require
from app.db import get_db
from app.dograh import completion, contract, provision
from app.dograh.client import Dograh, DograhError
from app.models import (
    ApiToken,
    Call,
    Integration,
    IntegrationRun,
    LlmKey,
    ToolCall,
    WebhookInbox,
)
from app.providers import registry, store
from app.providers.http import Outcome

router = APIRouter(prefix="/api/integrations", tags=["integrations"])
Db = Annotated[AsyncSession, Depends(get_db)]
Reader = Annotated[CurrentUser, Depends(require("agent.read"))]
Admin = Annotated[CurrentUser, Depends(require("integrations.manage"))]


def _iso(v: datetime | None) -> str | None:
    return v.isoformat() if v else None


def _card(s: registry.Service, r: Integration | None) -> dict[str, Any]:
    config, hints = (r.config, r.hints) if r else ({}, {})
    return {
        "key": s.key,
        "name": s.name,
        "group": s.group,
        "purpose": s.purpose,
        "required": s.required,
        "for_this_market": registry.for_market(s),
        "docs": s.docs,
        "managed": s.managed or None,
        "help": list(s.help),
        "state": r.state if r else "not_configured",
        "detail": r.detail if r else None,
        "latency_ms": r.latency_ms if r else None,
        "last_checked_at": _iso(r.last_checked_at) if r else None,
        "last_ok_at": _iso(r.last_ok_at) if r else None,
        "changed_at": _iso(r.rotated_at) if r else None,
        "fields": [
            {
                "key": f.key,
                "label": f.label,
                "secret": f.secret,
                "required": f.required,
                "help": f.help,
                "placeholder": f.placeholder,
                "advanced": f.advanced,
                "options": list(f.options),
                "value": None if f.secret else config.get(f.key),
                "saved": secretbox.mask(hints.get(f.key))
                if f.secret and r and f.key in r.secrets
                else None,
            }
            for f in s.fields
        ],
    }


def _service(key: str) -> registry.Service:
    s = registry.SERVICES.get(key)
    if s is None:
        raise HTTPException(404, "Unknown service")
    return s


@router.get("")
async def index(db: Db, _: Reader) -> dict[str, Any]:
    rows = {r.provider: r for r in await db.scalars(select(Integration))}
    return {
        "market": workspace.profile().market,
        "services": [_card(s, rows.get(s.key)) for s in registry.SERVICES.values()],
    }


async def run_test(db: AsyncSession, key: str, actor: str) -> dict[str, Any]:
    s = _service(key)
    started = datetime.now(UTC)
    config = await store.load(db, key)
    r = await store.row(db, key)
    if config is None and not s.managed:
        raise HTTPException(409, "Nothing to test yet: enter the details first")
    missing = [f.label for f in s.fields if f.required and not (config or {}).get(f.key)]
    out = (
        Outcome("configuration_required", f"Missing: {', '.join(missing)}")
        if missing
        else await s.test(db, config or {})
    )
    if r is None:  # a managed service has no settings row until its first test
        r = Integration(provider=key, config={}, secrets={}, hints={}, info={})
        db.add(r)
    r.state, r.detail, r.latency_ms = out.state, out.detail[:500], out.latency_ms
    r.last_checked_at = datetime.now(UTC)
    if out.info is not None:
        r.info = {**(r.info or {}), "report": out.info}
    if out.ok:
        r.last_ok_at = r.last_checked_at
    db.add(
        IntegrationRun(
            integration=key,
            action="test",
            ok=out.ok,
            actor=actor,
            summary={"state": out.state, "latency_ms": out.latency_ms},
            error=None if out.ok else out.detail[:500],
            started_at=started,
            finished_at=datetime.now(UTC),
        )
    )
    await db.flush()
    return _card(s, r)


class ConfigIn(BaseModel):
    values: dict[str, str | int | None]


@router.put("/{key}")
async def save(key: str, body: ConfigIn, request: Request, db: Db, user: Admin) -> dict[str, Any]:
    """Save and test in one step."""
    s = _service(key)
    if s.managed:
        raise HTTPException(409, s.managed)
    r = await store.row(db, key)
    have = {**(r.config if r else {}), **(r.secrets if r else {})}
    try:
        config, secrets = await registry.clean(s, dict(body.values), set(have))
    except registry.ConfigError as exc:
        raise HTTPException(422, str(exc)) from None
    # A saved key must never travel to a newly typed address: ask for it again.
    for f in ("base_url", "host"):
        moved = r is not None and f in config and r.config.get(f) not in (None, config[f])
        if moved and set(r.secrets) - set(secrets):
            raise HTTPException(422, "The address changed: enter the secret details again too")
    await store.save(db, key, config, secrets, user.member.email)
    await record(
        db,
        user.member,
        "integration.save",
        entity="integration",
        entity_id=key,
        detail={"changed": sorted([*config, *secrets])},
        ip=client_ip(request),
    )
    await db.commit()
    out = await run_test(db, key, user.member.email)
    await db.commit()
    return out


@router.post("/{key}/test")
async def test(key: str, db: Db, user: Admin) -> dict[str, Any]:
    out = await run_test(db, key, user.member.email)
    await db.commit()
    return out


@router.delete("/{key}")
async def disconnect(key: str, request: Request, db: Db, user: Admin) -> dict[str, bool]:
    r = await store.row(db, _service(key).key)
    if r is not None:
        await db.delete(r)
    if key == "dograh":  # Dograh's own copies stop working at once
        for kind in ("dograh", "tts"):
            t = await tokens.current(db, kind)
            if t:
                t.revoked_at = datetime.now(UTC)
    await record(
        db,
        user.member,
        "integration.disconnect",
        entity="integration",
        entity_id=key,
        ip=client_ip(request),
    )
    await db.commit()
    return {"ok": True}


@router.get("/{key}/history")
async def history(key: str, db: Db, _: Reader) -> list[dict[str, Any]]:
    rows = await db.scalars(
        select(IntegrationRun)
        .where(IntegrationRun.integration == key)
        .order_by(IntegrationRun.started_at.desc())
        .limit(30)
    )
    return [
        {
            "action": r.action,
            "ok": r.ok,
            "by": r.actor,
            "summary": r.summary,
            "error": r.error,
            "at": r.started_at.isoformat(),
        }
        for r in rows
    ]


# ---------------------------------------------------------------- Dograh


async def _api(db: AsyncSession) -> Dograh:
    api = await completion.client(db)
    if api is None:
        raise HTTPException(409, "Connect Dograh first")
    api.transport = registry.transport
    return api


@router.get("/dograh/status")
async def dograh_status(db: Db, _: Reader) -> dict[str, Any]:
    """What an operator needs to see: tokens, recent traffic, and deliveries that failed."""
    out: dict[str, Any] = {"tokens": {}}
    for kind in ("dograh", "tts"):
        t: ApiToken | None = await tokens.current(db, kind)
        out["tokens"][kind] = (
            {
                "ends_in": t.last4,
                "created_at": t.created_at.isoformat(),
                "last_used_at": _iso(t.last_used_at),
            }
            if t
            else None
        )
    r = await store.row(db, "dograh")
    tools = (
        await db.execute(
            select(
                ToolCall.tool_name,
                func.count(),
                func.count().filter(ToolCall.ok.is_(False)),
                func.percentile_cont(0.5).within_group(ToolCall.duration_ms),
                func.percentile_cont(0.95).within_group(ToolCall.duration_ms),
                func.max(ToolCall.created_at),
            )
            .where(
                ToolCall.tool_name.in_(contract.TOOLS),
                ToolCall.external_call_id.not_like("demo-%"),
            )
            .group_by(ToolCall.tool_name)
        )
    ).all()
    seen = {t[0]: t for t in tools}
    failed = await db.scalars(
        select(WebhookInbox)
        .where(WebhookInbox.provider == "dograh", WebhookInbox.status != "done")
        .order_by(WebhookInbox.received_at.desc())
        .limit(20)
    )
    return out | {
        "workflow_id": (r.config if r else {}).get("workflow_id"),
        "report": (r.info if r else {}).get("report"),
        "tools": [
            {
                "name": n,
                "purpose": contract.TOOLS[n][1],
                "calls": seen[n][1] if n in seen else 0,
                "errors": seen[n][2] if n in seen else 0,
                "median_ms": int(seen[n][3]) if n in seen else None,
                "p95_ms": int(seen[n][4]) if n in seen else None,
                "last_at": _iso(seen[n][5]) if n in seen else None,
            }
            for n in contract.TOOLS
        ],
        "last_call_at": _iso(
            await db.scalar(select(func.max(Call.started_at)).where(Call.provider == "dograh"))
        ),
        "waiting_reports": [
            {
                "id": str(w.id),
                "call": w.event_key.removeprefix("completed:"),
                "status": w.status,
                "attempts": w.attempts,
                "error": w.error,
                "received_at": w.received_at.isoformat(),
            }
            for w in failed
        ],
    }


class SetupIn(BaseModel):
    with_models: bool = True


@router.post("/dograh/setup")
async def dograh_setup(body: SetupIn, request: Request, db: Db, user: Admin) -> dict[str, Any]:
    """Create or update the agent in Dograh."""
    api = await _api(db)
    started, email = datetime.now(UTC), user.member.email  # read before any rollback
    try:
        out = await provision.provision(db, api, email, with_models=body.with_models)
    except (provision.ProvisionError, DograhError) as exc:
        await db.rollback()  # the previous token stays valid
        db.add(
            IntegrationRun(
                integration="dograh",
                action="setup",
                ok=False,
                actor=email,
                error=str(exc)[:500],
                started_at=started,
                finished_at=datetime.now(UTC),
            )
        )
        await db.commit()
        raise HTTPException(409, str(exc)) from None
    db.add(
        IntegrationRun(
            integration="dograh",
            action="setup",
            ok=True,
            actor=email,
            summary={"workflow_id": out["workflow_id"]},
            started_at=started,
            finished_at=datetime.now(UTC),
        )
    )
    await record(
        db,
        user.member,
        "dograh.setup",
        ip=client_ip(request),
        detail={"workflow_id": out["workflow_id"]},
    )
    await db.commit()
    out["service"] = await run_test(db, "dograh", user.member.email)
    await db.commit()
    return out


class TokenIn(BaseModel):
    kind: str = Field(pattern="^(dograh|tts)$")


@router.post("/dograh/token")
async def new_token(body: TokenIn, request: Request, db: Db, user: Admin) -> dict[str, str]:
    """For setting Dograh up by hand. Shown once; the previous token stops now."""
    token = await tokens.issue(db, body.kind, user.member.email)
    await record(db, user.member, "dograh.token", detail={"kind": body.kind}, ip=client_ip(request))
    await db.commit()
    return {"token": token}


@router.get("/dograh/bundle")
async def dograh_bundle(_: Admin) -> dict[str, Any]:
    return provision.bundle()


@router.post("/dograh/reports/{report_id}/retry")
async def retry_report(report_id: str, db: Db, _: Admin) -> dict[str, str]:
    import uuid

    w = await db.get(WebhookInbox, uuid.UUID(report_id))
    if w is None or w.status == "done":
        raise HTTPException(404, "Nothing to retry")
    w.status, w.attempts = "received", 0
    await db.flush()
    api = await completion.client(db)
    if api:
        api.transport = registry.transport
    return {"status": await completion.attempt(db, w.id, api)}


async def llm_state(db: AsyncSession) -> dict[str, dict[str, Any]]:
    """The state of each language-model provider, from its keys."""
    out: dict[str, dict[str, Any]] = {}
    now = datetime.now(UTC)
    for k in await db.scalars(select(LlmKey).where(LlmKey.revoked_at.is_(None))):
        g = out.setdefault(k.provider, {"keys": 0, "usable": 0, "states": []})
        g["keys"] += 1
        g["states"].append(k.health if k.enabled else "off")
        resting = k.cooldown_until and k.cooldown_until > now
        if k.enabled and not resting and k.health in ("healthy", "degraded", "untested"):
            g["usable"] += 1
    for g in out.values():
        st = set(g["states"])
        g["state"] = (
            "healthy"
            if st == {"healthy"}
            else "degraded"
            if g["usable"] and "healthy" in st
            else "connected"
            if g["usable"]
            else "quota_exhausted"
            if st & {"quota_exhausted", "rate_limited"}
            else "authentication_failed"
            if "authentication_failed" in st
            else "temporarily_unavailable"
            if "temporarily_unavailable" in st
            else "configuration_required"
        )
        g.pop("states")
    return out
