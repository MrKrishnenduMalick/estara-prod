"""Customer and call records for salespeople: intelligence, concerns, recommended actions,
recordings, consents, deals, meetings and follow-up messages."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import vocab
from app.audit import record
from app.auth import CurrentUser, client_ip, require
from app.crm import service as crm
from app.db import get_db
from app.dograh import policy
from app.followups import service as followups
from app.intel import build
from app.models import (
    Call,
    CallIntelligence,
    CallRecording,
    Concern,
    Consent,
    ContactPoint,
    Deal,
    KnowledgeDocument,
    Lead,
    LeadEvent,
    LeadProperty,
    Meeting,
    MessageTemplate,
    OutboundMessage,
    Pipeline,
    PipelineStage,
    Property,
    RecommendedAction,
    SiteVisit,
    TeamMember,
    TranscriptSegment,
    VisitStatusHistory,
)
from app.money import short_price
from app.recordings import service as recordings
from app.recordings import storage

router = APIRouter(prefix="/api", tags=["records"])
Db = Annotated[AsyncSession, Depends(get_db)]
Reader = Annotated[CurrentUser, Depends(require("leads.read"))]
Writer = Annotated[CurrentUser, Depends(require("leads.write"))]
CallReader = Annotated[CurrentUser, Depends(require("calls.read"))]


def _iso(v: datetime | date | None) -> str | None:
    return v.isoformat() if v else None


async def _lead(db: AsyncSession, lead_id: uuid.UUID) -> Lead:
    lead = await db.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(404, "Lead not found")
    return lead


async def _call(db: AsyncSession, call_id: uuid.UUID) -> Call:
    c = await db.get(Call, call_id)
    if c is None:
        raise HTTPException(404, "Call not found")
    return c


# ---------------------------------------------------------------- shapes


def concern_row(c: Concern) -> dict[str, Any]:
    return {
        "id": str(c.id),
        "text": c.text,
        "exact_words": c.exact_words,
        "context": c.context,
        "category": c.category,
        "status": c.status,
        "evidence": c.evidence,
        "needs_human": c.needs_human,
        "recommended_response": c.recommended_response,
        "source": c.source,
        "call_id": str(c.call_id) if c.call_id else None,
        "at": c.created_at.isoformat(),
        "resolved_at": _iso(c.resolved_at),
    }


def action_row(a: RecommendedAction) -> dict[str, Any]:
    return {
        "id": str(a.id),
        "lead_id": str(a.lead_id),
        "call_id": str(a.call_id) if a.call_id else None,
        "kind": a.kind,
        "title": a.title,
        "reason": a.reason,
        "evidence": a.evidence,
        "priority": a.priority,
        "due_at": _iso(a.due_at),
        "status": a.status,
        "edited_from": a.edited_from,
        "dismiss_reason": a.dismiss_reason,
        "task_id": str(a.task_id) if a.task_id else None,
        "decided_at": _iso(a.decided_at),
    }


def recording_row(r: CallRecording | None) -> dict[str, Any]:
    if r is None:
        return {
            "status": "pending" if policy.rules()["recording_enabled"] else "not_enabled",
            "detail": None,
            "id": None,
        }
    return {
        "id": str(r.id),
        "status": r.status,
        "detail": r.detail,
        "duration": r.duration_seconds,
        "bytes": r.bytes,
        "content_type": r.content_type,
        "started_at": _iso(r.started_at),
        "expires_at": _iso(r.expires_at) if r.status == "available" else None,
        "deleted_at": _iso(r.deleted_at),
        "call_id": str(r.call_id),
        "lead_id": str(r.lead_id) if r.lead_id else None,
    }


# ---------------------------------------------------------------- calls


@router.get("/calls/{call_id}/intelligence")
async def call_intelligence(call_id: uuid.UUID, db: Db, user: CallReader) -> dict[str, Any]:
    c = await _call(db, call_id)
    row = await db.get(CallIntelligence, c.id)
    segments = await build.segments_of(db, c)
    concerns = await db.scalars(
        select(Concern).where(Concern.call_id == c.id).order_by(Concern.created_at)
    )
    actions = await db.scalars(
        select(RecommendedAction)
        .where(RecommendedAction.call_id == c.id, RecommendedAction.status != "obsolete")
        .order_by(RecommendedAction.priority.desc())
    )
    rec = await db.scalar(select(CallRecording).where(CallRecording.call_id == c.id))
    return {
        "call": {
            "id": str(c.id),
            "provider": c.provider,
            "reference": c.external_call_id,
            "channel": c.channel,
            "status": c.status,
            "caller_number": c.caller_number,
            "called_number": c.called_number,
            "started_at": c.started_at.isoformat(),
            "ended_at": _iso(c.ended_at),
            "duration": c.duration_seconds,
            "ended_reason": c.ended_reason,
            "disclosure_given_at": _iso(c.disclosure_given_at),
            "recording_consent": c.recording_consent,
            "transcript_status": c.transcript_status
            if c.transcript_status != "none"
            else ("available" if segments else "none"),
            "lead_id": str(c.lead_id) if c.lead_id else None,
            "lead": c.lead.full_name if c.lead else None,
            "temperature": c.lead.temperature if c.lead else None,
        },
        "intelligence": row.data if row else None,
        "built_at": _iso(row.built_at) if row else None,
        "transcript": segments,
        "concerns": [concern_row(x) for x in concerns],
        "actions": [action_row(x) for x in actions],
        "recording": recording_row(rec)
        | {
            "can_play": user.can("recordings.play"),
            "can_download": user.can("recordings.download"),
            "can_delete": user.can("recordings.delete"),
        },
    }


@router.post("/calls/{call_id}/intelligence/rebuild")
async def rebuild(
    call_id: uuid.UUID, db: Db, user: Annotated[CurrentUser, Depends(require("leads.write"))]
) -> dict[str, Any]:
    c = await _call(db, call_id)
    row = await build.for_call(db, c)
    await db.commit()
    return {"ok": True, "language_model": row.llm_status, "by": user.member.email}


# ---------------------------------------------------------------- recordings


@router.get("/transcripts")
async def transcripts(db: Db, _: CallReader, q: str = "", page: int = 1) -> dict[str, Any]:
    """Calls with a transcript, newest first. With words: the lines that contain them."""
    size, words = 25, q.strip()[:120]
    if not words:
        stmt = select(Call, Lead).outerjoin(Lead, Lead.id == Call.lead_id)
        stmt = stmt.where(Call.transcript.is_not(None), Call.transcript != "")
        total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        rows = (
            await db.execute(
                stmt.order_by(Call.started_at.desc()).offset((max(1, page) - 1) * size).limit(size)
            )
        ).unique()
        items = [
            _transcript_row(c, lead, "agent", (c.transcript or "").split("\n")[0][:240], None)
            for c, lead in rows
        ]
    else:
        like = "%" + re.sub(r"([%_\\])", r"\\\1", words) + "%"
        stmt = (
            select(TranscriptSegment, Call, Lead)
            .join(Call, Call.id == TranscriptSegment.call_id)
            .outerjoin(Lead, Lead.id == Call.lead_id)
            .where(TranscriptSegment.text.ilike(like))
        )
        total = (
            await db.scalar(
                select(func.count())
                .select_from(TranscriptSegment)
                .where(TranscriptSegment.text.ilike(like))
            )
            or 0
        )
        rows = (
            await db.execute(
                stmt.order_by(Call.started_at.desc(), TranscriptSegment.position)
                .offset((max(1, page) - 1) * size)
                .limit(size)
            )
        ).unique()
        items = [_transcript_row(c, lead, s.speaker, s.text, s.at_seconds) for s, c, lead in rows]
    return {"total": total, "size": size, "items": items}


def _transcript_row(
    c: Call, lead: Lead | None, speaker: str, text: str, at: float | None
) -> dict[str, Any]:
    return {
        "call_id": str(c.id),
        "started_at": c.started_at.isoformat(),
        "channel": c.channel,
        "duration": c.duration_seconds,
        "lead_id": str(lead.id) if lead else None,
        "lead": lead.full_name if lead else None,
        "speaker": speaker,
        "text": text,
        "at_seconds": at,
    }


@router.get("/recordings")
async def list_recordings(
    db: Db, _: Annotated[CurrentUser, Depends(require("recordings.play"))], page: int = 1
) -> dict[str, Any]:
    q = select(CallRecording).where(CallRecording.status != "not_enabled")
    total = await db.scalar(select(func.count()).select_from(q.subquery())) or 0
    rows = list(
        await db.scalars(
            q.order_by(CallRecording.created_at.desc()).offset((max(page, 1) - 1) * 30).limit(30)
        )
    )
    leads = {
        x.id: x.full_name
        for x in await db.scalars(select(Lead).where(Lead.id.in_([r.lead_id for r in rows])))
    }
    return {
        "enabled": policy.rules()["recording_enabled"],
        "retention_days": recordings.retention_days(),
        "total": total,
        "items": [recording_row(r) | {"lead": leads.get(r.lead_id)} for r in rows],
    }


async def _audio(
    db: AsyncSession, call_id: uuid.UUID, user: CurrentUser, request: Request, action: str
) -> tuple[CallRecording, bytes]:
    r = await db.scalar(select(CallRecording).where(CallRecording.call_id == call_id))
    if r is None or r.status != "available" or not r.storage_key:
        raise HTTPException(404, "There is no recording for this call")
    if r.expires_at and r.expires_at <= datetime.now(UTC):
        raise HTTPException(410, "This recording has passed its retention period")
    try:
        data = await storage.get(r.storage_key)
    except storage.StorageError as exc:
        raise HTTPException(502, str(exc)) from None
    await record(db, user.member, action, entity="call", entity_id=call_id, ip=client_ip(request))
    await db.commit()
    return r, data


NO_STORE = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}


@router.get("/calls/{call_id}/recording")
async def play(
    call_id: uuid.UUID,
    request: Request,
    db: Db,
    user: Annotated[CurrentUser, Depends(require("recordings.play"))],
) -> Response:
    r, data = await _audio(db, call_id, user, request, "recording.play")
    return Response(data, media_type=r.content_type, headers=NO_STORE)


@router.get("/calls/{call_id}/recording/download")
async def download(
    call_id: uuid.UUID,
    request: Request,
    db: Db,
    user: Annotated[CurrentUser, Depends(require("recordings.download"))],
) -> Response:
    r, data = await _audio(db, call_id, user, request, "recording.download")
    ext = recordings.TYPES.get(r.content_type or "", "bin")
    name = f"call-{str(call_id)[:8]}.{ext}"
    return Response(
        data,
        media_type=r.content_type,
        headers=NO_STORE | {"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.delete("/calls/{call_id}/recording")
async def delete_recording(
    call_id: uuid.UUID,
    db: Db,
    user: Annotated[CurrentUser, Depends(require("recordings.delete"))],
) -> dict[str, bool]:
    r = await db.scalar(select(CallRecording).where(CallRecording.call_id == call_id))
    if r is None or not r.storage_key:
        raise HTTPException(404, "There is no recording for this call")
    try:
        await recordings.erase(db, r, reason="deleted by staff", actor=user.member)
    except storage.StorageError as exc:
        raise HTTPException(502, str(exc)) from None
    await db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- customer profile


@router.get("/leads/{lead_id}/profile")
async def profile(lead_id: uuid.UUID, db: Db, _: Reader) -> dict[str, Any]:
    """Everything a salesperson needs before ringing this person."""
    lead = await _lead(db, lead_id)
    calls = list(
        (
            await db.scalars(
                select(Call).where(Call.lead_id == lead.id).order_by(Call.started_at.desc())
            )
        ).unique()
    )
    points = (
        list(
            await db.scalars(select(ContactPoint).where(ContactPoint.contact_id == lead.contact_id))
        )
        if lead.contact_id
        else []
    )
    others = (
        list(
            await db.scalars(
                select(Lead).where(
                    Lead.contact_id == lead.contact_id,
                    Lead.id != lead.id,
                    Lead.merged_into_id.is_(None),
                )
            )
        )
        if lead.contact_id
        else []
    )
    concerns = await db.scalars(
        select(Concern).where(Concern.lead_id == lead.id).order_by(Concern.created_at.desc())
    )
    actions = await db.scalars(
        select(RecommendedAction)
        .where(RecommendedAction.lead_id == lead.id, RecommendedAction.status != "obsolete")
        .order_by(RecommendedAction.status != "open", RecommendedAction.priority.desc())
    )
    consents = await db.scalars(
        select(Consent)
        .where(Consent.lead_id == lead.id)
        .order_by(Consent.created_at.desc())
        .limit(50)
    )
    first = min([c.started_at for c in calls] + [lead.created_at])
    projects = {
        p.project.name
        for lp in await db.scalars(select(LeadProperty).where(LeadProperty.lead_id == lead.id))
        if (p := lp.property) and p.project
    }
    return {
        "customer": {
            "id": str(lead.id),
            "name": lead.full_name,
            "phone": lead.phone,
            "email": lead.email,
            "contact_points": [{"kind": p.kind, "value": p.value} for p in points],
            "source": vocab.LEAD_SOURCE_LABELS.get(lead.source, lead.source),
            "stage": vocab.STATUS_LABELS.get(lead.status, lead.status),
            "temperature": lead.temperature,
            "score": lead.score,
            "salesperson": lead.agent.full_name if lead.agent else None,
            "language": lead.language,
            "first_contact": first.isoformat(),
            "last_interaction": _iso(lead.last_contact_at or lead.updated_at),
            "projects": sorted(projects),
            "identity": lead.identity_method,
            "other_enquiries": [
                {"id": str(o.id), "stage": vocab.STATUS_LABELS.get(o.status)} for o in others
            ],
        },
        "requirements": await build.requirements(db, lead),
        "qualification": await build.qualification(db, lead),
        "properties": await build.properties(db, lead, calls[0] if calls else None),
        "concerns": [concern_row(c) for c in concerns],
        "actions": [action_row(a) for a in actions],
        "calls": [
            {
                "id": str(c.id),
                "started_at": c.started_at.isoformat(),
                "duration": c.duration_seconds,
                "status": c.status,
                "channel": c.channel,
                "has_transcript": bool(c.transcript),
            }
            for c in calls
        ],
        "consents": [
            {
                "kind": c.kind,
                "status": c.status,
                "method": c.method,
                "evidence": c.evidence,
                "at": c.created_at.isoformat(),
            }
            for c in consents
        ],
        "messages": await _messages(db, lead.id),
        "deals": [
            deal_row(d)
            for d in (await db.scalars(select(Deal).where(Deal.lead_id == lead.id))).unique()
        ],
        "journey": await journey(db, lead, calls),
    }


async def journey(db: AsyncSession, lead: Lead, calls: list[Call]) -> list[dict[str, Any]]:
    """The whole relationship in order, from first enquiry to deal."""
    out: list[tuple[datetime, str, str, str | None]] = []
    ordered = sorted(calls, key=lambda c: c.started_at)
    for i, c in enumerate(ordered):
        mins = f", {c.duration_seconds // 60} min" if c.duration_seconds else ""
        out.append(
            (
                c.started_at,
                "enquiry" if i == 0 else "call",
                ("First call" if i == 0 else "Call") + mins,
                str(c.id),
            )
        )
    if not ordered or lead.created_at < ordered[0].started_at:
        out.append((lead.created_at, "enquiry", "Enquiry received", None))
    kinds = {
        "status_change": "stage",
        "objection": "concern",
        "handoff": "handover",
        "requirement_change": "requirement",
        "buying_signal": "signal",
        "follow_up": "follow_up",
    }
    for e in await db.scalars(
        select(LeadEvent)
        .where(LeadEvent.lead_id == lead.id, LeadEvent.kind.in_(kinds))
        .order_by(LeadEvent.created_at)
        .limit(200)
    ):
        out.append((e.created_at, kinds[e.kind], e.detail, None))
    for lp in await db.scalars(
        select(LeadProperty).where(
            LeadProperty.lead_id == lead.id, LeadProperty.relation == "recommended"
        )
    ):
        out.append((lp.created_at, "match", f"Matched {lp.property.name}", str(lp.property_id)))
    names = {m.id: m.full_name for m in await db.scalars(select(TeamMember))}
    for v, h in (
        await db.execute(
            select(SiteVisit, VisitStatusHistory)
            .join(VisitStatusHistory, VisitStatusHistory.visit_id == SiteVisit.id)
            .where(SiteVisit.lead_id == lead.id)
            .order_by(VisitStatusHistory.at)
        )
    ).unique():
        by = f" by {names[h.user_id]}" if h.user_id in names else ""
        where = v.property.name if v.property else "the project"
        out.append(
            (
                h.at,
                "visit",
                f"Visit to {where}: {vocab.VISIT_LABELS[h.to_status].lower()}{by}",
                str(v.id),
            )
        )
    for d in (await db.scalars(select(Deal).where(Deal.lead_id == lead.id))).unique():
        out.append((d.created_at, "deal", f"Deal opened: {d.title}", str(d.id)))
        if d.closed_at:
            out.append((d.closed_at, "deal", f"Deal {d.stage.label.lower()}: {d.title}", str(d.id)))
    out.sort(key=lambda x: x[0])
    return [{"at": a.isoformat(), "kind": k, "text": t, "ref": r} for a, k, t, r in out]


# ---------------------------------------------------------------- recommended actions


@router.get("/actions")
async def my_actions(
    db: Db, user: Reader, mine: bool = False, limit: int = 30
) -> list[dict[str, Any]]:
    q = (
        select(RecommendedAction, Lead)
        .join(Lead, Lead.id == RecommendedAction.lead_id)
        .where(RecommendedAction.status == "open")
    )
    if mine:
        q = q.where(Lead.assigned_to == user.member.id)
    rows = (
        await db.execute(q.order_by(RecommendedAction.priority.desc()).limit(min(limit, 100)))
    ).unique()
    return [
        action_row(a) | {"lead": lead.full_name, "temperature": lead.temperature}
        for a, lead in rows
    ]


class Decision(BaseModel):
    decision: str = Field(pattern="^(accept|dismiss)$")
    title: str | None = Field(None, min_length=3, max_length=300)
    due_at: datetime | None = None
    assigned_to: uuid.UUID | None = None
    reason: str | None = Field(None, max_length=300)


TASK_KIND = {
    "call_back": "callback",
    "send_details": "send_details",
    "send_financing": "send_details",
    "answer_question": "send_details",
}


@router.post("/actions/{action_id}")
async def decide(action_id: uuid.UUID, body: Decision, db: Db, user: Writer) -> dict[str, Any]:
    """Accept (as it is or with your own wording), or dismiss with a reason. Accepting makes a
    task; it does not contact the buyer or confirm anything by itself."""
    a = await db.get(RecommendedAction, action_id, with_for_update=True)
    if a is None:
        raise HTTPException(404, "Recommendation not found")
    if a.status != "open":
        raise HTTPException(409, "Someone has already decided this one")
    a.decided_by, a.decided_at = user.member.id, datetime.now(UTC)
    if body.decision == "dismiss":
        a.status, a.dismiss_reason = "dismissed", body.reason
    else:
        a.status = "accepted"
        if body.title and body.title.strip() != a.title:
            a.edited_from, a.title, a.status = a.title, body.title.strip(), "edited"
        lead = await db.get(Lead, a.lead_id)
        task = await crm.add_follow_up(
            db,
            lead,
            TASK_KIND.get(a.kind, "follow_up"),
            note=a.title,
            due_at=body.due_at or a.due_at or datetime.now(UTC),
            created_by=f"staff:{user.member.full_name}",
        )
        if body.assigned_to:
            if await db.get(TeamMember, body.assigned_to) is None:
                raise HTTPException(404, "Team member not found")
            task.assigned_to = body.assigned_to
        else:
            task.assigned_to = task.assigned_to or user.member.id
        await db.flush()
        a.task_id = task.id
    await record(
        db,
        user.member,
        f"action.{a.status}",
        entity="action",
        entity_id=a.id,
        detail={"kind": a.kind},
    )
    await db.commit()
    return action_row(a)


# ---------------------------------------------------------------- concerns


class ConcernPatch(BaseModel):
    status: str = Field(pattern="^(open|answered|resolved)$")


@router.patch("/concerns/{concern_id}")
async def patch_concern(
    concern_id: uuid.UUID, body: ConcernPatch, db: Db, user: Writer
) -> dict[str, Any]:
    c = await db.get(Concern, concern_id)
    if c is None:
        raise HTTPException(404, "Concern not found")
    c.status = body.status
    done = body.status == "resolved"
    c.resolved_by = user.member.id if done else None
    c.resolved_at = datetime.now(UTC) if done else None
    c.needs_human = c.needs_human and not done
    await record(
        db,
        user.member,
        "concern.update",
        entity="concern",
        entity_id=c.id,
        detail={"status": body.status},
    )
    await db.commit()
    return concern_row(c)


# ---------------------------------------------------------------- consents


class ConsentIn(BaseModel):
    kind: str = Field(pattern="^(recording|transcription|email|whatsapp|sms|call)$")
    status: str = Field(pattern="^(granted|denied|withdrawn)$")
    evidence: str = Field(min_length=3, max_length=500)


@router.post("/leads/{lead_id}/consents")
async def add_consent(lead_id: uuid.UUID, body: ConsentIn, db: Db, user: Writer) -> dict[str, bool]:
    lead = await _lead(db, lead_id)
    await followups.record_consent(
        db,
        lead,
        body.kind,
        body.status,
        method="staff",
        evidence=body.evidence,
        by=user.member.email,
    )
    await record(
        db,
        user.member,
        "consent.record",
        entity="lead",
        entity_id=lead.id,
        detail={"kind": body.kind, "status": body.status},
    )
    await db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- follow-up messages


async def _messages(db: AsyncSession, lead_id: uuid.UUID | None = None) -> list[dict[str, Any]]:
    q = select(OutboundMessage, Lead).join(Lead, Lead.id == OutboundMessage.lead_id)
    if lead_id:
        q = q.where(OutboundMessage.lead_id == lead_id)
    return [
        {
            "id": str(m.id),
            "lead_id": str(m.lead_id),
            "lead": lead.full_name,
            "channel": m.channel,
            "status": m.status,
            "scheduled_at": m.scheduled_at.isoformat(),
            "sent_at": _iso(m.sent_at),
            "replied_at": _iso(m.replied_at),
            "attempts": m.attempts,
            "error": m.error,
        }
        for m, lead in (
            await db.execute(q.order_by(OutboundMessage.scheduled_at.desc()).limit(100))
        ).unique()
    ]


@router.get("/messages")
async def messages(db: Db, _: Reader) -> dict[str, Any]:
    templates = await db.scalars(select(MessageTemplate).order_by(MessageTemplate.channel))
    return {
        "messages": await _messages(db),
        "templates": [
            {
                "id": str(t.id),
                "channel": t.channel,
                "name": t.name,
                "language": t.language,
                "subject": t.subject,
                "body": t.body,
                "variables": t.variables,
                "approved": t.approved,
            }
            for t in templates
        ],
        "limits": {
            "per_enquiry": followups.MAX_PER_ENQUIRY,
            "attempts": followups.MAX_ATTEMPTS,
            "no_reply_days": followups.NO_REPLY_DAYS,
        },
    }


class MessageIn(BaseModel):
    channel: str = Field(pattern="^(email|whatsapp|sms)$")
    scheduled_at: datetime


@router.post("/leads/{lead_id}/messages")
async def schedule_message(
    lead_id: uuid.UUID, body: MessageIn, db: Db, user: Writer
) -> dict[str, Any]:
    lead = await _lead(db, lead_id)
    when = body.scheduled_at if body.scheduled_at.tzinfo else body.scheduled_at.replace(tzinfo=UTC)
    m, why = await followups.schedule(
        db, lead, channel=body.channel, when=when, actor=user.member.email
    )
    if m is None:
        raise HTTPException(409, why or "This message cannot be sent")
    await record(
        db,
        user.member,
        "message.schedule",
        entity="lead",
        entity_id=lead.id,
        detail={"channel": body.channel},
    )
    await db.commit()
    return {"id": str(m.id)}


@router.post("/messages/{message_id}/cancel")
async def cancel_message(message_id: uuid.UUID, db: Db, user: Writer) -> dict[str, bool]:
    m = await db.get(OutboundMessage, message_id, with_for_update=True)
    if m is None or m.status != "scheduled":
        raise HTTPException(409, "Only a scheduled message can be cancelled")
    m.status = "cancelled"
    await record(db, user.member, "message.cancel", entity="message", entity_id=m.id)
    await db.commit()
    return {"ok": True}


class TemplateIn(BaseModel):
    subject: str | None = Field(None, max_length=200)
    body: str = Field(min_length=10, max_length=2000)
    name: str = Field(min_length=2, max_length=80, pattern=r"^[a-z0-9_]+$")
    language: str = Field("en", max_length=12, pattern=r"^[a-z]{2}(_[A-Z]{2})?$")
    variables: list[str] = Field([], max_length=6)
    approved: bool = False


@router.put("/messages/templates/{template_id}")
async def save_template(
    template_id: uuid.UUID,
    body: TemplateIn,
    db: Db,
    user: Annotated[CurrentUser, Depends(require("settings.manage"))],
) -> dict[str, bool]:
    t = await db.get(MessageTemplate, template_id)
    if t is None:
        raise HTTPException(404, "Template not found")
    if bad := set(body.variables) - {"name", "company", "agent", "property"}:
        raise HTTPException(422, f"Unknown variable: {', '.join(sorted(bad))}")
    if t.channel in ("email", "sms") and "stop" not in body.body.lower():
        raise HTTPException(422, "Tell people how to opt out: include the word STOP")
    for k, v in body.model_dump().items():
        setattr(t, k, v)
    t.approved_by = user.member.id if body.approved else None
    await record(
        db,
        user.member,
        "template.approve" if body.approved else "template.edit",
        entity="template",
        entity_id=t.id,
    )
    await db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- deals and meetings


def deal_row(d: Deal) -> dict[str, Any]:
    return {
        "id": str(d.id),
        "lead_id": str(d.lead_id),
        "lead": d.lead.full_name,
        "title": d.title,
        "stage": d.stage.key,
        "stage_label": d.stage.label,
        "outcome": d.stage.outcome,
        "amount": float(d.amount) if d.amount is not None else None,
        "amount_text": short_price(d.amount, d.currency) if d.amount and d.currency else None,
        "currency": d.currency,
        "property": d.property.name if d.property else None,
        "property_id": str(d.property_id) if d.property_id else None,
        "expected_close": _iso(d.expected_close),
        "lost_reason": d.lost_reason,
        "created_at": d.created_at.isoformat(),
        "closed_at": _iso(d.closed_at),
    }


async def _pipeline(db: AsyncSession) -> tuple[Pipeline, list[PipelineStage]]:
    p = await db.scalar(select(Pipeline).order_by(Pipeline.is_default.desc()).limit(1))
    if p is None:
        raise HTTPException(409, "No pipeline is set up")
    stages = await db.scalars(
        select(PipelineStage)
        .where(PipelineStage.pipeline_id == p.id)
        .order_by(PipelineStage.position)
    )
    return p, list(stages)


@router.get("/deals")
async def deals(db: Db, _: Reader) -> dict[str, Any]:
    p, stages = await _pipeline(db)
    rows = (await db.scalars(select(Deal).order_by(Deal.updated_at.desc()).limit(500))).unique()
    return {
        "pipeline": p.name,
        "stages": [{"key": s.key, "label": s.label, "outcome": s.outcome} for s in stages],
        "deals": [deal_row(d) for d in rows],
    }


class DealIn(BaseModel):
    lead_id: uuid.UUID
    property_id: uuid.UUID | None = None
    title: str | None = Field(None, max_length=200)
    amount: Decimal | None = Field(None, gt=0)
    currency: str | None = Field(None, pattern="^[A-Z]{3}$")
    expected_close: date | None = None


DealWriter = Annotated[CurrentUser, Depends(require("deals.write"))]


@router.post("/deals")
async def add_deal(body: DealIn, db: Db, user: DealWriter) -> dict[str, Any]:
    lead = await _lead(db, body.lead_id)
    prop = await db.get(Property, body.property_id) if body.property_id else None
    if body.property_id and prop is None:
        raise HTTPException(404, "Property not found")
    p, stages = await _pipeline(db)
    d = Deal(
        lead_id=lead.id,
        property_id=prop.id if prop else None,
        pipeline_id=p.id,
        stage_id=stages[0].id,
        title=body.title
        or f"{lead.full_name or 'Buyer'}: {prop.name if prop else 'enquiry'}"[:200],
        amount=body.amount or (prop.price_amount if prop else None),
        currency=body.currency or (prop.currency if prop else None),
        expected_close=body.expected_close,
        owner_id=user.member.id,
    )
    db.add(d)
    await crm.advance(db, lead, "negotiation", actor=f"staff:{user.member.full_name}")
    await db.flush()
    await record(db, user.member, "deal.create", entity="deal", entity_id=d.id)
    await db.commit()
    await db.refresh(d, ["lead", "property", "stage"])
    return deal_row(d)


class DealPatch(BaseModel):
    stage: str | None = None
    amount: Decimal | None = Field(None, gt=0)
    expected_close: date | None = None
    lost_reason: str | None = Field(None, max_length=300)


@router.patch("/deals/{deal_id}")
async def patch_deal(
    deal_id: uuid.UUID, body: DealPatch, db: Db, user: DealWriter
) -> dict[str, Any]:
    d = await db.get(Deal, deal_id)
    if d is None:
        raise HTTPException(404, "Deal not found")
    if body.stage:
        _p, stages = await _pipeline(db)
        s = next((x for x in stages if x.key == body.stage), None)
        if s is None:
            raise HTTPException(422, "Unknown stage")
        d.stage_id = s.id
        d.closed_at = datetime.now(UTC) if s.outcome != "open" else None
        actor = f"staff:{user.member.full_name}"
        if s.outcome == "won":
            await crm.advance(db, d.lead, "converted", actor=actor)
        elif s.outcome == "lost":
            await crm.advance(db, d.lead, "lost", actor=actor)
        else:
            await crm.advance(db, d.lead, "negotiation", actor=actor)
    for f in ("amount", "expected_close", "lost_reason"):
        if getattr(body, f) is not None:
            setattr(d, f, getattr(body, f))
    await record(
        db,
        user.member,
        "deal.update",
        entity="deal",
        entity_id=d.id,
        detail=body.model_dump(exclude_none=True, mode="json"),
    )
    await db.commit()
    await db.refresh(d, ["stage", "lead", "property"])
    return deal_row(d)


class MeetingIn(BaseModel):
    kind: str = Field("office", pattern="^(office|video|phone)$")
    starts_at: datetime
    location: str | None = Field(None, max_length=300)
    notes: str | None = Field(None, max_length=2000)


@router.get("/meetings")
async def meetings(db: Db, _: Reader, lead_id: uuid.UUID | None = None) -> list[dict[str, Any]]:
    q = select(Meeting, Lead).join(Lead, Lead.id == Meeting.lead_id)
    if lead_id:
        q = q.where(Meeting.lead_id == lead_id)
    return [
        {
            "id": str(m.id),
            "lead_id": str(m.lead_id),
            "lead": lead.full_name,
            "kind": m.kind,
            "starts_at": m.starts_at.isoformat(),
            "location": m.location,
            "status": m.status,
            "notes": m.notes,
        }
        for m, lead in (await db.execute(q.order_by(Meeting.starts_at.desc()).limit(200))).unique()
    ]


@router.post("/leads/{lead_id}/meetings")
async def add_meeting(lead_id: uuid.UUID, body: MeetingIn, db: Db, user: Writer) -> dict[str, str]:
    lead = await _lead(db, lead_id)
    m = Meeting(lead_id=lead.id, owner_id=user.member.id, **body.model_dump())
    db.add(m)
    await db.flush()
    await record(db, user.member, "meeting.create", entity="meeting", entity_id=m.id)
    await db.commit()
    return {"id": str(m.id)}


class MeetingPatch(BaseModel):
    status: str = Field(pattern="^(planned|held|cancelled)$")


@router.patch("/meetings/{meeting_id}")
async def patch_meeting(
    meeting_id: uuid.UUID, body: MeetingPatch, db: Db, user: Writer
) -> dict[str, bool]:
    m = await db.get(Meeting, meeting_id)
    if m is None:
        raise HTTPException(404, "Meeting not found")
    m.status = body.status
    await record(db, user.member, "meeting.update", entity="meeting", entity_id=m.id)
    await db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- evidence


@router.get("/evidence")
async def evidence(ref: str, db: Db, _: Reader) -> dict[str, Any]:
    """Open an evidence id: the record it names, as it is now, and whether it has changed."""
    kind, _sep, rest = ref.partition(":")
    from app.properties import engine
    from app.properties.evidence import unit

    if kind == "unit":
        code, _s, _version = rest.partition("@")
        p = await db.scalar(select(Property).where(Property.property_code == code))
        if p:
            return {
                "kind": "unit",
                "title": p.name,
                "facts": engine.spoken(p),
                "unchanged_since": unit(p) == ref,
                "link": f"/app/property/?id={p.id}",
            }
    elif kind == "doc":
        doc_id = rest.split(":")[0]
        try:
            d = await db.get(KnowledgeDocument, uuid.UUID(doc_id))
        except ValueError:
            d = None
        if d:
            return {
                "kind": "document",
                "title": d.title,
                "facts": {"status": d.status, "version": d.version},
                "unchanged_since": f":v{d.version}" in ref and d.status == "verified",
                "link": f"/app/knowledge/?id={d.id}",
            }
    elif kind == "faq":
        return {"kind": "faq", "title": "Approved answers", "facts": {}, "link": "/app/settings/"}
    raise HTTPException(404, "That evidence is no longer on file")
