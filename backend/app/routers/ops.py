"""Calls, site visits, team and analytics (staff)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import distinct, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import vocab
from app.audit import record
from app.auth import CurrentUser, hash_password, require
from app.db import get_db
from app.dograh import contract
from app.models import (
    BuyerPreferences,
    Call,
    CallSummary,
    FollowUp,
    Lead,
    LeadEvent,
    LeadProperty,
    Project,
    Property,
    Role,
    SiteVisit,
    TeamMember,
    ToolCall,
)
from app.routers.crm import visit_row
from app.settings import get_settings
from app.visits import service as visits

router = APIRouter(prefix="/api", tags=["operations"])
Db = Annotated[AsyncSession, Depends(get_db)]


def call_row(c: Call, s: CallSummary | None = None) -> dict[str, Any]:
    return {
        "id": str(c.id),
        "provider": c.provider,
        "external_call_id": c.external_call_id,
        "channel": c.channel,
        "status": c.status,
        "started_at": c.started_at.isoformat(),
        "duration": c.duration_seconds,
        "ended_reason": c.ended_reason,
        "cost_usd": float(c.cost_usd) if c.cost_usd is not None else None,
        "lead_id": str(c.lead_id) if c.lead_id else None,
        "lead": c.lead.full_name if c.lead else None,
        "temperature": c.lead.temperature if c.lead else None,
        "summary": s.summary if s else None,
        "language": c.language,
        "flags": len(((c.state or {}).get("audit") or {}).get("flags") or []),
        "data_source": c.data_source,
    }


@router.get("/calls")
async def calls(
    db: Db,
    _: Annotated[CurrentUser, Depends(require("calls.read"))],
    channel: str | None = None,
    page: int = 1,
) -> dict[str, Any]:
    stmt = select(Call)
    if channel:
        stmt = stmt.where(Call.channel == channel)
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = list(
        (
            await db.scalars(
                stmt.order_by(Call.started_at.desc()).offset((max(page, 1) - 1) * 30).limit(30)
            )
        ).unique()
    )
    sums = {
        s.call_id: s
        for s in await db.scalars(
            select(CallSummary).where(CallSummary.call_id.in_([c.id for c in rows]))
        )
    }
    return {"total": total, "items": [call_row(c, sums.get(c.id)) for c in rows]}


@router.get("/calls/{call_id}")
async def call_detail(
    call_id: uuid.UUID, db: Db, _: Annotated[CurrentUser, Depends(require("calls.read"))]
) -> dict:
    c = await db.get(Call, call_id)
    if c is None:
        raise HTTPException(404, "Call not found")
    s = await db.get(CallSummary, c.id)
    tools = await db.scalars(
        select(ToolCall)
        .where(ToolCall.external_call_id == c.external_call_id)
        .order_by(ToolCall.created_at)
    )
    return call_row(c, s) | {
        "transcript": c.transcript,
        "language": c.language,
        "audit": (c.state or {}).get("audit"),
        "decisions": (c.state or {}).get("decisions", [])[-30:],
        "structured": s.structured if s else {},
        "summary_source": s.source if s else None,
        "tool_calls": [
            {
                "tool": t.tool_name,
                "arguments": t.arguments,
                "result": t.result,
                "ok": t.ok,
                "ms": t.duration_ms,
                "at": t.created_at.isoformat(),
            }
            for t in tools
        ],
    }


@router.get("/visits")
async def list_visits(
    db: Db,
    _: Annotated[CurrentUser, Depends(require("visits.read"))],
    start: datetime | None = None,
    days: int = 21,
    status: str | None = None,
) -> list[dict[str, Any]]:
    start = start or (datetime.now(UTC) - timedelta(days=7))
    stmt = select(SiteVisit).where(
        SiteVisit.scheduled_at >= start,
        SiteVisit.scheduled_at < start + timedelta(days=min(days, 92)),
    )
    if status:
        stmt = stmt.where(SiteVisit.status == status)
    return [
        visit_row(v) for v in (await db.scalars(stmt.order_by(SiteVisit.scheduled_at))).unique()
    ]


STAFF_DECISIONS = {"confirmed", "completed", "no_show"}


class VisitPatch(BaseModel):
    status: str | None = None
    slot_id: uuid.UUID | None = None
    assigned_to: uuid.UUID | None = None
    notes: str | None = Field(None, max_length=2000)


@router.patch("/visits/{visit_id}")
async def patch_visit(
    visit_id: uuid.UUID,
    body: VisitPatch,
    db: Db,
    user: Annotated[CurrentUser, Depends(require("visits.write"))],
) -> dict:
    v = await db.get(SiteVisit, visit_id)
    if v is None:
        raise HTTPException(404, "Visit not found")
    actor = f"staff:{user.member.full_name}"
    if body.status and body.status not in vocab.VISIT_STATUSES:
        raise HTTPException(422, "Unknown visit status")
    if body.status in STAFF_DECISIONS and not user.can("visits.confirm"):
        raise HTTPException(403, "Your role cannot confirm visits")
    try:
        if body.slot_id:
            if v.status == "confirmed" and not user.can("visits.confirm"):
                raise HTTPException(403, "Your role cannot move a confirmed visit")
            await visits.move(db, v, v.property, body.slot_id, user.member)
        if body.status == "confirmed":
            await visits.confirm(db, v, user.member)
        elif body.status:
            await visits.set_status(db, v, body.status, actor=actor)
    except visits.VisitError as exc:
        raise HTTPException(409, str(exc)) from None
    if body.assigned_to:
        v.assigned_to = body.assigned_to
    if body.notes is not None:
        v.notes = body.notes
    await record(
        db,
        user.member,
        "visit.update",
        entity="visit",
        entity_id=v.id,
        detail=body.model_dump(exclude_none=True, mode="json"),
    )
    await db.commit()
    await db.refresh(v, ["lead", "property", "agent", "confirmer", "requested_slot"])
    return visit_row(v)


@router.get("/visits/slots/{property_id}")
async def slots(
    property_id: uuid.UUID, db: Db, _: Annotated[CurrentUser, Depends(require("visits.read"))]
) -> list[dict]:
    p = await db.get(Property, property_id)
    if p is None or p.project_id is None:
        raise HTTPException(404, "No project for this property")
    proj = await db.get(Project, p.project_id)
    rows = await visits.open_slots(db, proj, limit=12)
    await db.commit()
    return [
        {
            "slot_id": str(s.id),
            "time": visits.label(s.starts_at, p.city),
            "left": s.capacity - s.booked,
        }
        for s in rows
    ]


class VisitIn(BaseModel):
    lead_id: uuid.UUID
    property_id: uuid.UUID
    slot_id: uuid.UUID


@router.post("/visits")
async def create_visit(
    body: VisitIn, db: Db, user: Annotated[CurrentUser, Depends(require("visits.write"))]
) -> dict:
    lead, p = await db.get(Lead, body.lead_id), await db.get(Property, body.property_id)
    if lead is None or p is None:
        raise HTTPException(404, "Lead or property not found")
    try:
        v = await visits.book(
            db,
            lead,
            p,
            body.slot_id,
            actor=f"staff:{user.member.full_name}",
            data_source=lead.data_source,
        )
        if user.can("visits.confirm"):
            await visits.confirm(db, v, user.member)
    except visits.VisitError as exc:
        raise HTTPException(409, str(exc)) from None
    await record(db, user.member, "visit.create", entity="visit", entity_id=v.id)
    await db.commit()
    await db.refresh(v, ["lead", "property", "agent", "confirmer", "requested_slot"])
    return visit_row(v)


# ---------------------------------------------------------------- notifications


@router.get("/notifications")
async def notifications(
    db: Db,
    user: Annotated[CurrentUser, Depends(require("leads.read"))],
    unread: bool = False,
    limit: int = 30,
) -> list[dict[str, Any]]:
    from app.models import Notification

    q = select(Notification).order_by(Notification.created_at.desc()).limit(min(limit, 100))
    if unread:
        q = q.where(Notification.read_at.is_(None))
    if not user.can("leads.write") or user.member.role == "agent":
        # Sales agents see what concerns their own buyers (or nobody's yet).
        q = q.where(
            or_(Notification.assigned_to == user.member.id, Notification.assigned_to.is_(None))
        )
    return [
        {
            "id": str(n.id),
            "kind": n.kind,
            "title": n.title,
            "body": n.body,
            "lead_id": str(n.lead_id) if n.lead_id else None,
            "read": n.read_at is not None,
            "delivered": n.delivered,
            "at": n.created_at.isoformat(),
        }
        for n in await db.scalars(q)
    ]


@router.post("/notifications/{notification_id}/read")
async def read_notification(
    notification_id: uuid.UUID,
    db: Db,
    _: Annotated[CurrentUser, Depends(require("leads.read"))],
) -> dict[str, bool]:
    from app.models import Notification

    n = await db.get(Notification, notification_id)
    if n is None:
        raise HTTPException(404, "Notification not found")
    n.read_at = n.read_at or datetime.now(UTC)
    await db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- team


@router.get("/team")
async def team(db: Db, _: Annotated[CurrentUser, Depends(require("team.read"))]) -> list[dict]:
    members = list(await db.scalars(select(TeamMember).order_by(TeamMember.full_name)))
    open_leads = dict(
        (
            await db.execute(
                select(Lead.assigned_to, func.count())
                .where(Lead.status.not_in(["converted", "lost"]))
                .group_by(Lead.assigned_to)
            )
        ).all()
    )
    hot = dict(
        (
            await db.execute(
                select(Lead.assigned_to, func.count())
                .where(Lead.temperature == "hot")
                .group_by(Lead.assigned_to)
            )
        ).all()
    )
    won = dict(
        (
            await db.execute(
                select(Lead.assigned_to, func.count())
                .where(Lead.status == "converted")
                .group_by(Lead.assigned_to)
            )
        ).all()
    )
    upcoming = dict(
        (
            await db.execute(
                select(SiteVisit.assigned_to, func.count())
                .where(
                    SiteVisit.scheduled_at >= datetime.now(UTC),
                    SiteVisit.status.in_(vocab.OPEN_VISIT_STATUSES),
                )
                .group_by(SiteVisit.assigned_to)
            )
        ).all()
    )
    done = dict(
        (
            await db.execute(
                select(SiteVisit.assigned_to, func.count())
                .where(SiteVisit.status == "completed")
                .group_by(SiteVisit.assigned_to)
            )
        ).all()
    )
    tasks = dict(
        (
            await db.execute(
                select(FollowUp.assigned_to, func.count())
                .where(FollowUp.status.in_(["open", "in_progress"]))
                .group_by(FollowUp.assigned_to)
            )
        ).all()
    )
    roles = {r.name: r.label for r in await db.scalars(select(Role))}
    return [
        {
            "id": str(m.id),
            "name": m.full_name,
            "email": m.email,
            "role": m.role,
            "role_label": roles.get(m.role, m.role),
            "title": m.title,
            "cities": m.cities,
            "active": m.active,
            "two_step": m.mfa_enabled,
            "open_leads": open_leads.get(m.id, 0),
            "hot_leads": hot.get(m.id, 0),
            "converted": won.get(m.id, 0),
            "upcoming_visits": upcoming.get(m.id, 0),
            "completed_visits": done.get(m.id, 0),
            "open_tasks": tasks.get(m.id, 0),
            "last_login_at": m.last_login_at.isoformat() if m.last_login_at else None,
        }
        for m in members
    ]


class MemberIn(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=1, max_length=120)
    role: str
    password: str | None = Field(None, min_length=12, max_length=256)  # local sign-in only
    cities: list[str] = []
    title: str | None = None


@router.post("/team")
async def add_member(
    body: MemberIn, db: Db, user: Annotated[CurrentUser, Depends(require("team.manage"))]
) -> dict:
    if body.role not in vocab.ROLES:
        raise HTTPException(422, "Unknown role")
    if get_settings().auth_mode == "local" and not body.password:
        raise HTTPException(422, "Give them a first password (12 characters or more)")
    if await db.scalar(select(TeamMember).where(TeamMember.email == body.email.lower())):
        raise HTTPException(409, "That email already has an account")
    m = TeamMember(
        email=body.email.lower(),
        full_name=body.full_name,
        role=body.role,
        password_hash=hash_password(body.password) if body.password else None,
        cities=body.cities,
        title=body.title,
    )
    db.add(m)
    await record(db, user.member, "team.create", entity="team_member", detail={"email": m.email})
    await db.commit()
    return {"id": str(m.id)}


class MemberPatch(BaseModel):
    role: str | None = None
    active: bool | None = None
    cities: list[str] | None = None
    reset_two_step: bool = False  # for someone who lost their authenticator


@router.patch("/team/{member_id}")
async def patch_member(
    member_id: uuid.UUID,
    body: MemberPatch,
    db: Db,
    user: Annotated[CurrentUser, Depends(require("team.manage"))],
) -> dict:
    m = await db.get(TeamMember, member_id)
    if m is None:
        raise HTTPException(404, "Team member not found")
    if m.id == user.member.id and (body.active is False or (body.role and body.role != "admin")):
        raise HTTPException(409, "You cannot remove your own admin access")
    if body.role:
        if body.role not in vocab.ROLES:
            raise HTTPException(422, "Unknown role")
        if m.role != body.role:
            m.session_version += 1  # signed-in sessions end when access changes
        m.role = body.role
    if body.active is not None:
        if m.active and not body.active:
            m.session_version += 1
        m.active = body.active
    if body.reset_two_step:
        m.mfa_enabled, m.mfa_secret_enc, m.mfa_last_step = False, None, None
        m.session_version += 1
    if body.cities is not None:
        m.cities = body.cities
    await record(
        db,
        user.member,
        "team.update",
        entity="team_member",
        entity_id=m.id,
        detail=body.model_dump(exclude_none=True),
    )
    await db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- analytics


@router.get("/analytics")
async def analytics(
    db: Db, _: Annotated[CurrentUser, Depends(require("analytics.read"))], days: int = 30
) -> dict[str, Any]:
    since = datetime.now(UTC) - timedelta(days=min(days, 365))

    async def count(stmt: Any) -> int:
        return await db.scalar(stmt) or 0

    live = Lead.merged_into_id.is_(None)  # a merged call record is the same buyer
    total_leads = await count(select(func.count()).select_from(Lead).where(live))
    new_leads = await count(
        select(func.count()).select_from(Lead).where(live, Lead.created_at >= since)
    )
    by_temp = dict(
        (
            await db.execute(
                select(Lead.temperature, func.count()).where(live).group_by(Lead.temperature)
            )
        ).all()
    )
    by_status = dict(
        (
            await db.execute(select(Lead.status, func.count()).where(live).group_by(Lead.status))
        ).all()
    )
    by_source = dict(
        (
            await db.execute(select(Lead.source, func.count()).where(live).group_by(Lead.source))
        ).all()
    )
    active_buyers = await count(
        select(func.count())
        .select_from(Lead)
        .where(live, Lead.last_contact_at >= since, Lead.status.not_in(["converted", "lost"]))
    )
    visits_completed = await count(
        select(func.count())
        .select_from(SiteVisit)
        .where(SiteVisit.status == "completed", SiteVisit.updated_at >= since)
    )
    from app.models import TransferEvent

    handoffs = await count(
        select(func.count()).select_from(TransferEvent).where(TransferEvent.created_at >= since)
    )
    unanswered = await count(
        select(func.count())
        .select_from(LeadEvent)
        .where(LeadEvent.kind == "unanswered", LeadEvent.created_at >= since)
    )
    calls = await count(select(func.count()).select_from(Call).where(Call.started_at >= since))
    avg = await db.scalar(
        select(func.avg(Call.duration_seconds)).where(
            Call.started_at >= since, Call.duration_seconds.is_not(None)
        )
    )
    visits_total = await count(
        select(func.count()).select_from(SiteVisit).where(SiteVisit.created_at >= since)
    )
    visits_up = await count(
        select(func.count())
        .select_from(SiteVisit)
        .where(
            SiteVisit.scheduled_at >= datetime.now(UTC),
            SiteVisit.status.in_(vocab.OPEN_VISIT_STATUSES),
        )
    )
    due = await count(
        select(func.count())
        .select_from(FollowUp)
        .where(
            FollowUp.status.in_(["open", "in_progress"]),
            FollowUp.due_at <= datetime.now(UTC) + timedelta(days=1),
        )
    )
    day = func.date_trunc("day", Call.started_at)
    per_day = [
        {"day": d.date().isoformat(), "calls": n}
        for d, n in (
            await db.execute(
                select(day, func.count())
                .where(Call.started_at >= since)
                .group_by(day)
                .order_by(day)
            )
        ).all()
    ]
    lday = func.date_trunc("day", Lead.created_at)
    leads_day = [
        {"day": d.date().isoformat(), "leads": n}
        for d, n in (
            await db.execute(
                select(lday, func.count())
                .where(Lead.created_at >= since)
                .group_by(lday)
                .order_by(lday)
            )
        ).all()
    ]
    objections = dict(
        (
            await db.execute(
                select(LeadEvent.category, func.count())
                .where(LeadEvent.kind == "objection")
                .group_by(LeadEvent.category)
                .order_by(func.count().desc())
                .limit(8)
            )
        ).all()
    )
    from app.models import CallIntelligence

    real = Call.provider != "simulated"
    state = dict(
        (
            await db.execute(
                select(Call.status, func.count())
                .where(Call.started_at >= since, real)
                .group_by(Call.status)
            )
        ).all()
    )
    incoming = sum(state.values())
    transfers = dict(
        (
            await db.execute(
                select(TransferEvent.status, func.count())
                .where(TransferEvent.created_at >= since)
                .group_by(TransferEvent.status)
            )
        ).all()
    )
    searches = (
        await db.execute(
            select(
                func.count(),
                func.count().filter(ToolCall.result["status"].astext == "ok"),
                func.count().filter(ToolCall.result["status"].astext == "no_match"),
            ).where(ToolCall.tool_name == "search_units", ToolCall.created_at >= since)
        )
    ).one()
    claims = (
        await db.execute(
            select(
                func.count().filter(CallIntelligence.unsupported_claims > 0),
                func.coalesce(func.sum(CallIntelligence.unsupported_claims), 0),
                func.count(),
            ).where(
                CallIntelligence.built_at >= since,
                CallIntelligence.data["fact_check"].astext == "done",
            )
        )
    ).one()
    tasks_made = await count(
        select(func.count()).select_from(FollowUp).where(FollowUp.created_at >= since)
    )
    tasks_done = await count(
        select(func.count())
        .select_from(FollowUp)
        .where(FollowUp.created_at >= since, FollowUp.status == "done")
    )
    visits_confirmed = await count(
        select(func.count()).select_from(SiteVisit).where(SiteVisit.confirmed_at >= since)
    )
    # Qualified means the same everywhere: they told us a budget and what kind of home.
    basics = select(func.count()).select_from(BuyerPreferences)
    basics = basics.join(Lead, Lead.id == BuyerPreferences.lead_id).where(
        live,
        BuyerPreferences.budget_amount.is_not(None),
        or_(
            BuyerPreferences.bedrooms_min.is_not(None),
            func.jsonb_array_length(BuyerPreferences.property_types) > 0,
        ),
    )
    qualified = await count(basics)
    qualified_new = await count(basics.where(Lead.created_at >= since))
    speed = (
        await db.execute(
            select(
                func.count(),
                func.percentile_cont(0.5).within_group(ToolCall.duration_ms),
                func.percentile_cont(0.95).within_group(ToolCall.duration_ms),
            )
            .join(Call, Call.external_call_id == ToolCall.external_call_id)
            .where(
                ToolCall.created_at >= since,
                Call.provider == "dograh",
                Call.external_call_id.not_like("demo-%"),  # scripted, so not a measurement
                ToolCall.tool_name.in_(contract.TOOLS),
            )
        )
    ).one()

    # Each step counts leads with a record of it, never a guess from the current stage.
    def leads_with(table: Any, *where: Any) -> Any:
        return (
            select(func.count(distinct(table.lead_id)))
            .join(Lead, Lead.id == table.lead_id)
            .where(live, *where)
        )

    real = SiteVisit.status.in_(
        ["requested", "confirmed", "reschedule_requested", "completed", "no_show"]
    )
    funnel = [
        {"stage": "All leads", "count": total_leads},
        {"stage": "Qualified: budget and home type known", "count": qualified},
        {
            "stage": "Matched to a property",
            "count": await count(leads_with(LeadProperty, LeadProperty.relation == "recommended")),
        },
        {"stage": "Asked for a visit", "count": await count(leads_with(SiteVisit, real))},
        {
            "stage": "Visited",
            "count": await count(leads_with(SiteVisit, SiteVisit.status == "completed")),
        },
        {"stage": "Bought", "count": by_status.get("converted", 0)},
    ]
    recent = [
        {
            "kind": e.kind,
            "detail": e.detail,
            "at": e.created_at.isoformat(),
            "lead_id": str(e.lead_id),
            "actor": e.actor,
        }
        for e in await db.scalars(select(LeadEvent).order_by(LeadEvent.created_at.desc()).limit(15))
    ]
    return {
        "days": days,
        "kpis": {
            "total_leads": total_leads,
            "new_leads": new_leads,
            "hot_leads": by_temp.get("hot", 0),
            "qualified": qualified,
            "calls": calls,
            "avg_call_seconds": int(avg or 0),
            "visits_booked": visits_total,
            "upcoming_visits": visits_up,
            "follow_ups_due": due,
            "converted": by_status.get("converted", 0),
            "incoming_calls": incoming,
            "answered_calls": incoming - state.get("missed", 0) - state.get("failed", 0),
            "missed_calls": state.get("missed", 0),
            "qualified_new": qualified_new,
            "qualification_rate": round(100 * qualified_new / new_leads, 1) if new_leads else None,
            "visits_confirmed": visits_confirmed,
            "transfers_completed": transfers.get("transferred", 0),
            "transfers_failed": transfers.get("failed", 0),
            "callbacks": transfers.get("callback", 0),
            "follow_ups_created": tasks_made,
            "follow_ups_done": tasks_done,
            "active_buyers": active_buyers,
            "visits_completed": visits_completed,
            "handoffs": handoffs,
            "unanswered_questions": unanswered,
            "conversion_rate": round(100 * by_status.get("converted", 0) / total_leads, 1)
            if total_leads
            else 0.0,
        },
        "matching": {
            "searches": searches[0],
            "with_a_match": searches[1],
            "no_match": searches[2],
        },
        "claims": {
            "calls_checked": claims[2],
            "calls_flagged": claims[0],
            "statements_flagged": int(claims[1]),
        },
        # Time ESTARA took to answer Dograh. Speech latency is measured in Dograh.
        "tool_latency": {
            "calls": speed[0],
            "median_ms": int(speed[1]) if speed[1] is not None else None,
            "p95_ms": int(speed[2]) if speed[2] is not None else None,
        },
        "by_temperature": by_temp,
        "by_status": by_status,
        "by_source": by_source,
        "funnel": funnel,
        "calls_per_day": per_day,
        "leads_per_day": leads_day,
        "objections": objections,
        "recent_activity": recent,
    }
