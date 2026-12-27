"""Follow-up messages: email, WhatsApp (approved templates) and SMS (US and Australia), only
after the buyer asked for one. Limits are fixed here:

- the buyer must have agreed to the channel and not opted out;
- the template must be approved by an administrator;
- three delivery attempts per message, at most two messages per enquiry in 30 days;
- no reply within three days creates a task for a person, and nothing more is sent.

There is no outbound calling in this release (locked plan: inbound-only V1)."""

from __future__ import annotations

import logging
import re
import uuid
from datetime import UTC, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import workspace
from app.crm import service as crm
from app.memory import service as memory
from app.models import (
    Consent,
    Contact,
    ContactPoint,
    FollowUp,
    Lead,
    MessageTemplate,
    OutboundMessage,
    Property,
)

log = logging.getLogger("estara.followups")
CHANNELS = ("email", "whatsapp", "sms")
SMS_MARKETS = ("US", "AU")
MAX_ATTEMPTS, MAX_PER_ENQUIRY, NO_REPLY_DAYS = 3, 2, 3
BACKOFF = (timedelta(minutes=5), timedelta(minutes=30), timedelta(hours=3))
STOP_WORDS = {"stop", "unsubscribe", "cancel", "end", "quit", "stopall", "optout", "opt out"}
DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_DAY = re.compile(r"\b(mon|tue|wed|thu|fri|sat|sun)(?:day|s|sday|nesday|r|rs|rsday|urday)?\b")
_MONTHS = "january february march april may june july august september october november december"
_MONTH = {n: i for i, full in enumerate(_MONTHS.split(), 1) for n in (full, full[:3], full[:4])}
ZONES = {
    "AE": "Asia/Dubai",
    "US": "America/New_York",
    "GB": "Europe/London",
    "AU": "Australia/Sydney",
    "IN": "Asia/Kolkata",
}


def parse_when(said: str | None, p: Any = None, now: datetime | None = None) -> datetime | None:
    """'tomorrow evening', 'next Tuesday', 'in two weeks', '15 March', '2027-03-15' -> a
    moment in working hours in the workspace's market. None when it cannot be read."""
    t = (said or "").lower().strip()
    if not t:
        return None
    zone = getattr(p, "timezone", "") or ZONES.get(getattr(p, "market", "") or "", "Asia/Dubai")
    tz = ZoneInfo(zone)
    now = (now or datetime.now(UTC)).astimezone(tz)
    hour = 17 if "evening" in t else 14 if "afternoon" in t else 10
    m = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", t)
    minute = 0
    if m:
        hour = int(m[1]) % 12 + (12 if m[3] == "pm" else 0)
        minute = int(m[2] or 0)
    day = None
    iso = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", t)
    try:
        if iso:
            day = now.date().replace(int(iso[1]), int(iso[2]), int(iso[3]))
        elif any(w in t for w in ("tomorrow", "kal")):
            day = now.date() + timedelta(days=1)
        elif re.search(r"\b(today|tonight|this (morning|afternoon|evening)|now|asap)\b", t):
            day = now.date()
    except ValueError:
        return None
    if day is None:
        words = {
            "a": 1,
            "an": 1,
            "one": 1,
            "two": 2,
            "couple of": 2,
            "three": 3,
            "four": 4,
            "five": 5,
            "six": 6,
            "few": 3,
        }
        n = re.search(
            r"\b(\d{1,3}|a couple of|a few|an?|one|two|three|four|five|six|next)\s+"
            r"(day|week|month|year)s?\b",
            t,
        )
        d = _DAY.search(t)
        weekday = next(i for i, x in enumerate(DAYS) if x.startswith(d[1])) if d else None
        date_ = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?([a-z]+)\b", t)
        month_first = re.search(r"\b([a-z]+)\s+(\d{1,2})(?:st|nd|rd|th)?\b", t)
        named = None
        if date_ and date_[2] in _MONTH:
            named = (int(date_[1]), _MONTH[date_[2]])
        elif month_first and month_first[1] in _MONTH:
            named = (int(month_first[2]), _MONTH[month_first[1]])
        try:
            if named:
                year = re.search(r"\b(20\d{2})\b", t)
                day = now.date().replace(
                    year=int(year[1]) if year else now.year, month=named[1], day=named[0]
                )
                if day < now.date() and not year:
                    day = day.replace(year=day.year + 1)
            elif weekday is not None:
                ahead = (weekday - now.weekday()) % 7 or 7
                day = now.date() + timedelta(days=ahead)
            elif n:
                raw = n[1].removeprefix("a ").strip() if n[1] not in ("a", "an") else "a"
                count = int(raw) if raw.isdigit() else words.get(raw, 1)
                unit = {"day": 1, "week": 7, "month": 30, "year": 365}[n[2]]
                day = now.date() + timedelta(days=count * unit)
            elif month := next((_MONTH[w] for w in re.findall(r"[a-z]+", t) if w in _MONTH), 0):
                day = now.date().replace(month=month, day=1)
                if day <= now.date():
                    day = day.replace(year=day.year + 1)
            elif "weekend" in t:
                day = now.date() + timedelta(days=(5 - now.weekday()) % 7 or 7)
        except ValueError:
            return None
    if day is None:
        return None
    at = datetime.combine(day, time(min(max(hour, 9), 19), minute), tz)
    if at <= now:
        at = now + timedelta(hours=1)
    return at.astimezone(UTC)


# ---------------------------------------------------------------- consent


async def consent_for(db: AsyncSession, lead: Lead, kind: str) -> str | None:
    """granted, denied, withdrawn, or None when never asked. The newest answer wins, across
    every enquiry by the same person."""
    q = select(Consent.status).where(Consent.kind == kind)
    q = (
        q.where(or_(Consent.lead_id == lead.id, Consent.contact_id == lead.contact_id))
        if lead.contact_id
        else q.where(Consent.lead_id == lead.id)
    )
    return await db.scalar(q.order_by(Consent.created_at.desc()).limit(1))


async def record_consent(
    db: AsyncSession,
    lead: Lead,
    kind: str,
    status: str,
    *,
    method: str,
    evidence: str | None = None,
    by: str = "system",
    call_id: uuid.UUID | None = None,
) -> Consent:
    row = Consent(
        lead_id=lead.id,
        contact_id=lead.contact_id,
        call_id=call_id,
        kind=kind,
        status=status,
        market=workspace.profile().market,
        method=method,
        evidence=evidence,
        recorded_by=by,
    )
    db.add(row)
    if status in ("denied", "withdrawn"):
        for m in await db.scalars(
            select(OutboundMessage).where(
                OutboundMessage.lead_id == lead.id,
                OutboundMessage.channel == kind,
                OutboundMessage.status == "scheduled",
            )
        ):
            m.status, m.error = "cancelled", "The buyer opted out"
    await db.flush()
    return row


# ---------------------------------------------------------------- scheduling


async def _blocked(db: AsyncSession, lead: Lead, channel: str) -> str | None:
    """Why a message on this channel may not be sent (checked when scheduled and when sent)."""
    status = await consent_for(db, lead, channel)
    if status in ("denied", "withdrawn"):
        return f"They opted out of {channel} messages"
    if status != "granted":
        return f"They have not agreed to {channel} messages"
    if channel == "email" and not lead.email:
        return "No email address on file"
    if channel in ("whatsapp", "sms") and not lead.phone:
        return "No phone number on file"
    if channel == "sms" and workspace.profile().market not in SMS_MARKETS:
        return "SMS is only used in the US and Australia"
    return None


async def template_for(db: AsyncSession, channel: str) -> MessageTemplate | None:
    return await db.scalar(
        select(MessageTemplate)
        .where(MessageTemplate.channel == channel, MessageTemplate.approved.is_(True))
        .order_by(MessageTemplate.created_at.desc())
        .limit(1)
    )


async def schedule(
    db: AsyncSession,
    lead: Lead,
    *,
    channel: str,
    when: datetime,
    task: FollowUp | None = None,
    call_id: uuid.UUID | None = None,
    agreed: bool = False,
    evidence: str | None = None,
    template: MessageTemplate | None = None,
    actor: str = "ai",
) -> tuple[OutboundMessage | None, str | None]:
    """(the scheduled message, None) or (None, why not). The sales task exists either way."""
    if channel not in CHANNELS:
        return None, "Unknown channel"
    if agreed:
        await record_consent(
            db,
            lead,
            channel,
            "granted",
            method="spoken",
            evidence=evidence or "Agreed on the call",
            by="voice agent" if actor == "ai" else actor,
            call_id=call_id,
        )
    if why := await _blocked(db, lead, channel):
        return None, why
    template = template or await template_for(db, channel)
    if template is None:
        return None, f"No approved {channel} template yet"
    recent = await db.scalar(
        select(func.count())
        .select_from(OutboundMessage)
        .where(
            OutboundMessage.lead_id == lead.id,
            OutboundMessage.status.not_in(["cancelled", "blocked"]),
            OutboundMessage.created_at > datetime.now(UTC) - timedelta(days=30),
        )
    )
    if (recent or 0) >= MAX_PER_ENQUIRY:
        return None, "This buyer already has the most messages allowed; a person should call"
    key = f"{lead.id}:{channel}:{when:%Y%m%d}"
    there = await db.scalar(select(OutboundMessage).where(OutboundMessage.dedupe_key == key))
    if there is not None:
        return there, None
    row = OutboundMessage(
        lead_id=lead.id,
        follow_up_id=task.id if task else None,
        template_id=template.id,
        channel=channel,
        dedupe_key=key,
        scheduled_at=when,
        max_attempts=MAX_ATTEMPTS,
        created_by=actor,
    )
    db.add(row)
    await db.flush()
    return row, None


async def render(db: AsyncSession, m: OutboundMessage, t: MessageTemplate) -> dict[str, Any]:
    lead = await db.get(Lead, m.lead_id)
    from app.models import LeadProperty

    prop = await db.scalar(
        select(Property.name)
        .join(LeadProperty, LeadProperty.property_id == Property.id)
        .where(LeadProperty.lead_id == lead.id, LeadProperty.relation == "recommended")
        .order_by(LeadProperty.created_at.desc())
        .limit(1)
    )
    values = {
        "name": (lead.full_name or "there").split()[0],
        "company": workspace.company_name(),
        "agent": workspace.agent_name(),
        "property": prop or "your property search",
    }

    def fill(raw: str) -> str:
        return re.sub(r"\{\{\s*(\w+)\s*\}\}", lambda x: values.get(x[1], ""), raw)

    return {
        "to": lead.email if m.channel == "email" else memory.clean_phone(lead.phone) or "",
        "subject": fill(t.subject or f"From {workspace.company_name()}"),
        "body": fill(t.body),
        "template": t.name,
        "language": t.language,
        "parameters": [values.get(v, "") for v in t.variables],
    }


# ---------------------------------------------------------------- sending (worker)


async def due(db: AsyncSession, limit: int = 50) -> list[uuid.UUID]:
    return list(
        await db.scalars(
            select(OutboundMessage.id)
            .where(
                OutboundMessage.status == "scheduled",
                OutboundMessage.scheduled_at <= datetime.now(UTC),
            )
            .order_by(OutboundMessage.scheduled_at)
            .limit(limit)
        )
    )


async def send(
    db: AsyncSession, message_id: uuid.UUID, senders: dict[str, Any] | None = None
) -> str:
    """Send one due message. The row is claimed and committed before the provider is called, so
    a crash can lose a message (a person is told) but can never send it twice."""
    from app.providers import messaging

    m = await db.scalar(
        select(OutboundMessage)
        .where(OutboundMessage.id == message_id, OutboundMessage.status == "scheduled")
        .with_for_update(skip_locked=True)
    )
    if m is None:
        return "skipped"
    lead = await db.get(Lead, m.lead_id)
    t = await db.get(MessageTemplate, m.template_id) if m.template_id else None
    why = await _blocked(db, lead, m.channel)
    if why is None and (t is None or not t.approved):
        why = "The template is no longer approved"
    if why:
        m.status, m.error = "blocked", why
        await _to_person(db, m, lead, f"Message not sent: {why}")
        await db.commit()
        return "blocked"
    content = await render(db, m, t)
    m.status, m.attempts = "sending", m.attempts + 1
    await db.commit()
    try:
        fn = (senders or messaging.SENDERS)[m.channel]
        ref = await fn(db, content)
        m.status, m.provider_message_id, m.sent_at, m.error = "sent", ref, datetime.now(UTC), None
        await crm.event(db, lead, "follow_up", f"{m.channel} follow-up sent", actor="system")
    except messaging.SendError as exc:
        m.error = str(exc)[:400]
        if exc.retry and m.attempts < m.max_attempts:
            m.status = "scheduled"
            m.scheduled_at = datetime.now(UTC) + BACKOFF[min(m.attempts, len(BACKOFF)) - 1]
        else:
            m.status = "failed"
            await _to_person(db, m, lead, f"{m.channel} message failed: {m.error}")
    await db.commit()
    return m.status


async def _to_person(db: AsyncSession, m: OutboundMessage, lead: Lead, note: str) -> None:
    task = await crm.add_follow_up(
        db, lead, "callback", note=note, due_at=datetime.now(UTC), created_by="system"
    )
    await db.flush()
    m.no_reply_task_id = task.id


async def recover_and_close(db: AsyncSession) -> dict[str, int]:
    """Messages stuck in 'sending' (a crash) go to a person; messages nobody answered create
    one task and end the sequence."""
    now, stuck, silent = datetime.now(UTC), 0, 0
    for m in list(
        await db.scalars(select(OutboundMessage).where(OutboundMessage.status == "sending"))
    ):
        m.status, m.error = "failed", "Interrupted while sending; it may or may not have arrived"
        await _to_person(db, m, await db.get(Lead, m.lead_id), "Check whether a message arrived")
        stuck += 1
    for m in list(
        await db.scalars(
            select(OutboundMessage).where(
                OutboundMessage.status.in_(["sent", "delivered"]),
                OutboundMessage.replied_at.is_(None),
                OutboundMessage.no_reply_task_id.is_(None),
                OutboundMessage.sent_at < now - timedelta(days=NO_REPLY_DAYS),
            )
        )
    ):
        lead = await db.get(Lead, m.lead_id)
        await _to_person(db, m, lead, f"No reply to the {m.channel} follow-up: call them")
        silent += 1
    await db.commit()
    return {"interrupted": stuck, "no_reply": silent}


# ---------------------------------------------------------------- replies


async def inbound(db: AsyncSession, channel: str, sender: str, body: str) -> dict[str, Any]:
    """A reply arrived. STOP withdraws consent on that channel at once."""
    if channel == "email":
        q = ContactPoint.value == sender.lower().strip()
    else:
        q = ContactPoint.value == re.sub(r"\D", "", sender)
    leads = list(
        await db.scalars(
            select(Lead)
            .join(Contact, Contact.id == Lead.contact_id)
            .join(ContactPoint, ContactPoint.contact_id == Contact.id)
            .where(q, Lead.merged_into_id.is_(None))
            .order_by(Lead.updated_at.desc())
        )
    )
    if not leads:
        return {"matched": False}
    lead = leads[0]
    stop = re.sub(r"[^a-z ]", "", body.lower()).strip() in STOP_WORDS
    for m in await db.scalars(
        select(OutboundMessage).where(
            OutboundMessage.lead_id.in_([x.id for x in leads]),
            OutboundMessage.channel == channel,
            OutboundMessage.status.in_(["sent", "delivered"]),
            OutboundMessage.replied_at.is_(None),
        )
    ):
        m.replied_at, m.status = datetime.now(UTC), "replied"
    if stop:
        for x in leads:
            await record_consent(
                db, x, channel, "withdrawn", method="message", evidence=body[:200], by="the buyer"
            )
    else:
        await crm.assign(db, lead)
        await crm.add_follow_up(
            db,
            lead,
            "callback",
            note=f"Replied by {channel}: {body[:300]}",
            due_at=datetime.now(UTC),
            created_by="system",
        )
    await crm.event(
        db,
        lead,
        "follow_up",
        f"Opted out of {channel}" if stop else f"Replied by {channel}",
        actor="buyer",
    )
    await db.flush()
    return {"matched": True, "opted_out": stop, "lead_id": str(lead.id)}
