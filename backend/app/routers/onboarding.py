"""Guided setup: the steps, whether each is really done (checked from the database, not from a
ticked box), and the go-live gate. Workspace settings live here too."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any
from zoneinfo import available_timezones

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import workspace
from app.audit import record
from app.auth import CurrentUser, client_ip, require
from app.db import get_db
from app.dograh import policy
from app.models import (
    Call,
    Integration,
    KnowledgeDocument,
    LlmKey,
    Property,
    SiteVisit,
    TeamMember,
    ToolCall,
    TransferEvent,
    Workspace,
)
from app.properties import engine, evidence
from app.providers import registry
from app.recordings import service as recordings
from app.settings import get_settings

router = APIRouter(prefix="/api/workspace", tags=["workspace"])
Db = Annotated[AsyncSession, Depends(get_db)]
Reader = Annotated[CurrentUser, Depends(require("agent.read"))]
Admin = Annotated[CurrentUser, Depends(require("settings.manage"))]
GOOD = ("healthy", "connected")


async def _facts(db: AsyncSession) -> dict[str, Any]:
    async def count(stmt: Any) -> int:
        return await db.scalar(stmt) or 0

    services = {r.provider: r for r in await db.scalars(select(Integration))}
    keys = {
        p: n
        for p, n in (
            await db.execute(
                select(LlmKey.provider, func.count())
                .where(
                    LlmKey.revoked_at.is_(None),
                    LlmKey.enabled.is_(True),
                    LlmKey.last_success_at.is_not(None),
                )
                .group_by(LlmKey.provider)
            )
        ).all()
    }
    live = [
        p
        for p in (
            await db.scalars(select(Property).where(Property.availability.in_(engine.LIVE)))
        ).unique()
        if evidence.is_fresh(p)
    ]
    real = (
        select(func.count())
        .select_from(Call)
        .where(
            Call.provider == "dograh",
            Call.status == "ended",
            Call.external_call_id.not_like("demo-%"),
        )
    )
    return {
        "services": services,
        "keys": keys,
        "team": await count(
            select(func.count()).select_from(TeamMember).where(TeamMember.active.is_(True))
        ),
        "sellers": await count(
            select(func.count())
            .select_from(TeamMember)
            .where(TeamMember.active.is_(True), TeamMember.role.in_(["agent", "manager"]))
        ),
        "units": len(live),
        "docs": await count(
            select(func.count())
            .select_from(KnowledgeDocument)
            .where(KnowledgeDocument.status == "verified", KnowledgeDocument.archived.is_(False))
        ),
        "phone_calls": await count(real.where(Call.channel == "phone")),
        "browser_calls": await count(real.where(Call.channel == "web")),
        "transcripts": await count(real.where(Call.transcript_status == "available")),
        "tool_calls": await count(
            select(func.count())
            .select_from(ToolCall)
            .join(Call, Call.external_call_id == ToolCall.external_call_id)
            .where(Call.provider == "dograh", Call.external_call_id.not_like("demo-%"))
        ),
        "confirmed_visits": await count(
            select(func.count())
            .select_from(SiteVisit)
            .where(SiteVisit.confirmed_by_user_id.is_not(None), SiteVisit.data_source != "demo")
        ),
        "handovers": await count(
            select(func.count())
            .select_from(TransferEvent)
            .where(TransferEvent.status.in_(["transferred", "callback"]))
        ),
    }


def _state(f: dict[str, Any], key: str) -> str:
    r = f["services"].get(key)
    return r.state if r else "not_configured"


CARRIERS = ("twilio", "telnyx", "vobiz", "other_carrier")


async def checklist(db: AsyncSession) -> dict[str, Any]:
    f = await _facts(db)
    w = await db.get(Workspace, workspace.profile().id)
    signed = (w.settings or {}).get("sign_off") or {}
    voice = [k for k in ("deepgram", "rumik") if _state(f, k) in GOOD]
    phone = [k for k in CARRIERS if _state(f, k) in GOOD]

    def step(key: str, title: str, done: bool, detail: str, where: str) -> dict[str, Any]:
        return {"key": key, "title": title, "done": done, "detail": detail, "where": where}

    steps = [
        step(
            "company",
            "Company and market",
            bool((w.settings or {}).get("profile_reviewed_at")),
            f"{w.company_name}, {policy.MARKETS[w.market]['name']}",
            "company",
        ),
        step(
            "address",
            "Public address",
            _state(f, "cloudflare") in GOOD,
            get_settings().public_base_url or "Not set on the server",
            "integrations",
        ),
        step(
            "keys",
            "Language-model keys",
            f["keys"].get("groq", 0) > 0 and f["keys"].get("gemini", 0) > 0,
            f"{sum(f['keys'].values())} working; one for Groq and one for Gemini are needed",
            "keys",
        ),
        step(
            "voice",
            "Listening and speaking",
            len(voice) == 2,
            f"{len(voice)} of 2 connected (Deepgram, Rumik)",
            "integrations",
        ),
        step(
            "dograh",
            "Phone agent in Dograh",
            _state(f, "dograh") == "healthy",
            f["services"]["dograh"].detail or ""
            if "dograh" in f["services"]
            else "Connect Dograh, then set up the agent",
            "integrations",
        ),
        step(
            "number",
            "Phone number",
            bool(phone),
            ", ".join(registry.SERVICES[k].name for k in phone) or "Connect a phone provider",
            "integrations",
        ),
        step(
            "team",
            "Sales team",
            f["sellers"] > 0,
            f"{f['team']} people, {f['sellers']} in sales",
            "team",
        ),
        step(
            "inventory",
            "Projects and units",
            f["units"] > 0,
            f"{f['units']} units available and recently confirmed",
            "inventory",
        ),
        step(
            "knowledge",
            "Approved documents",
            f["docs"] > 0,
            f"{f['docs']} verified",
            "knowledge",
        ),
        step(
            "test_call",
            "Test call",
            f["phone_calls"] + f["browser_calls"] > 0 and f["transcripts"] > 0,
            f"{f['phone_calls']} phone and {f['browser_calls']} browser calls completed",
            "test",
        ),
    ]
    # The locked go-live gate. "Proven" items come from records; the rest need a named person.
    gate = [
        ("phone_call", "A real phone call completed end to end", f["phone_calls"] > 0, False),
        ("tools", "The agent used ESTARA's tools on a real call", f["tool_calls"] > 0, False),
        ("visit", "A staff member confirmed a visit", f["confirmed_visits"] > 0, False),
        ("handover", "A transfer or callback worked", f["handovers"] > 0, False),
        ("interrupt", "Interruption and a 15-minute call were tried and sounded right", None, True),
        ("claims", "The agent refused to invent a price or discount when tested", None, True),
        ("disclosure", "Counsel approved the disclosure and consent wording", None, True),
        ("dpa", "Data-processing agreement, privacy notice and pilot agreement signed", None, True),
        ("brand", "Public brand and trademark check done", None, True),
        ("backup", "A database backup was restored as a test", None, True),
    ]
    items = [
        {
            "key": k,
            "title": t,
            "needs_person": manual,
            "done": bool(signed.get(k)) if manual else bool(proven),
            "by": (signed.get(k) or {}).get("by"),
            "at": (signed.get(k) or {}).get("at"),
        }
        for k, t, proven, manual in gate
    ]
    return {
        "steps": steps,
        "gate": items,
        "ready": all(s["done"] for s in steps) and all(i["done"] for i in items),
        "activated_at": w.activated_at.isoformat() if w.activated_at else None,
        "is_demo": w.is_demo,
    }


@router.get("/setup")
async def setup(db: Db, _: Reader) -> dict[str, Any]:
    return await checklist(db)


class SignOff(BaseModel):
    key: str
    done: bool


@router.post("/setup/sign-off")
async def sign_off(body: SignOff, request: Request, db: Db, user: Admin) -> dict[str, Any]:
    manual = {i["key"] for i in (await checklist(db))["gate"] if i["needs_person"]}
    if body.key not in manual:
        raise HTTPException(422, "ESTARA checks this one itself")
    w = await db.get(Workspace, workspace.profile().id)
    signed = dict((w.settings or {}).get("sign_off") or {})
    if body.done:
        signed[body.key] = {"by": user.member.email, "at": datetime.now(UTC).isoformat()}
    else:
        signed.pop(body.key, None)
    w.settings = {**(w.settings or {}), "sign_off": signed}
    await record(
        db,
        user.member,
        "setup.sign_off",
        detail={"item": body.key, "done": body.done},
        ip=client_ip(request),
    )
    await db.commit()
    return await checklist(db)


@router.post("/activate")
async def activate(request: Request, db: Db, user: Admin) -> dict[str, Any]:
    state = await checklist(db)
    if not state["ready"]:
        left = [x["title"] for x in state["steps"] + state["gate"] if not x["done"]]
        raise HTTPException(409, "Not ready yet: " + "; ".join(left[:5]))
    w = await db.get(Workspace, workspace.profile().id)
    w.activated_at = w.activated_at or datetime.now(UTC)
    await record(db, user.member, "workspace.activate", ip=client_ip(request))
    await db.commit()
    return await checklist(db)


# ---------------------------------------------------------------- settings


def _settings(w: Workspace) -> dict[str, Any]:
    s = get_settings()
    own = w.settings or {}
    return {
        "company_name": w.company_name,
        "agent_name": w.agent_name,
        "market": w.market,
        "markets": [
            {"key": k, "name": m["name"], "currency": m["currency"], "legal_review": m["review"]}
            for k, m in policy.MARKETS.items()
        ],
        "timezone": w.timezone,
        "is_demo": w.is_demo,
        "transfer_number": own.get("transfer_number") or "",
        "inventory_stale_days": evidence.stale_days(),
        "agent_notes": own.get("agent_notes") or "",
        "llm_call_analysis": own.get("llm_call_analysis", True),
        "call_rules": policy.rules(),
        "disclosure_preview": policy.greeting(),
        "recording_retention_days": recordings.retention_days(),
        "retention": {
            "recording_max": s.recording_retention_days,
            "transcript": s.transcript_retention_days,
            "audit": s.audit_retention_days,
        },
        "call_limits": {
            "offer_handover_after": s.handover_offer_seconds,
            "maximum": s.max_call_seconds,
        },
    }


@router.get("/settings")
async def get_workspace_settings(db: Db, _: Reader) -> dict[str, Any]:
    return _settings(await db.get(Workspace, workspace.profile().id))


class SettingsIn(BaseModel):
    company_name: str | None = Field(None, min_length=2, max_length=160)
    agent_name: str | None = Field(None, min_length=2, max_length=60)
    market: str | None = Field(None, pattern="^(AE|US|GB|AU|IN)$")
    timezone: str | None = Field(None, max_length=48)
    transfer_number: str | None = Field(None, pattern=r"^(\+\d{8,15})?$")
    inventory_stale_days: int | None = Field(None, ge=1, le=180)
    agent_notes: str | None = Field(None, max_length=3000)
    llm_call_analysis: bool | None = None
    recording_enabled: bool | None = None
    recording_acknowledged: bool = False
    recording_retention_days: int | None = Field(None, ge=1, le=90)
    disclosure: str | None = Field(None, max_length=600)


@router.put("/settings")
async def put_workspace_settings(
    body: SettingsIn, request: Request, db: Db, user: Admin
) -> dict[str, Any]:
    w = await db.get(Workspace, workspace.profile().id)
    own, given = dict(w.settings or {}), body.model_dump(exclude_unset=True)
    if given.get("timezone") and given["timezone"] not in available_timezones():
        raise HTTPException(422, "Unknown time zone")
    if given.get("disclosure"):
        text = given["disclosure"].lower()
        if not any(
            x in text
            for x in (" ai ", " ai,", " ai.", "artificial", "virtual assistant", "automated")
        ):
            raise HTTPException(422, "The greeting must say that the caller is speaking to an AI")
        if "transcri" not in text and "record" not in text:
            raise HTTPException(422, "The greeting must say that the call is transcribed")
    rules = dict(own.get("call_rules") or {})
    if given.get("recording_enabled") and not rules.get("recording_enabled"):
        if not body.recording_acknowledged:
            raise HTTPException(
                409,
                "Confirm that recording is lawful in your market and that callers will be asked",
            )
        rules["recording_enabled_by"] = user.member.email
        rules["recording_enabled_at"] = datetime.now(UTC).isoformat()
    for f in ("recording_enabled", "disclosure"):
        if f in given:
            rules[f] = given[f]
    own["call_rules"] = rules
    for f in ("company_name", "agent_name", "market", "timezone"):
        if given.get(f):
            setattr(w, f, given[f].strip())
    for f in (
        "transfer_number",
        "inventory_stale_days",
        "agent_notes",
        "llm_call_analysis",
        "recording_retention_days",
    ):
        if f in given:
            own[f] = given[f]
    own["profile_reviewed_at"] = own.get("profile_reviewed_at") or datetime.now(UTC).isoformat()
    w.settings = own
    await record(
        db,
        user.member,
        "workspace.settings",
        detail={"changed": sorted(given)},
        ip=client_ip(request),
    )
    await db.commit()
    await workspace.use(db, w.id, user_id=user.member.id)
    voice = {
        "company_name",
        "agent_name",
        "transfer_number",
        "agent_notes",
        "recording_enabled",
        "disclosure",
    }
    return _settings(w) | {"set_up_agent_again": bool(voice & given.keys())}
