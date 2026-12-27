"""Site-visit slots and bookings. Slots are generated per project for the next two weeks in
the project's own time zone. The AI can only *request* a visit; staff confirm it."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.crm import service as crm
from app.models import (
    Lead,
    Project,
    Property,
    Setting,
    SiteVisit,
    TeamMember,
    VisitOffer,
    VisitSlot,
)
from app.vocab import OPEN_VISIT_STATUSES
from app.workspace import is_demo, profile

CITY_TZ = {
    "Dubai": "Asia/Dubai",
    "Abu Dhabi": "Asia/Dubai",
    "London": "Europe/London",
    "Manchester": "Europe/London",
    "Birmingham": "Europe/London",
    "New York": "America/New_York",
    "Houston": "America/Chicago",
    "Chicago": "America/Chicago",
    "Los Angeles": "America/Los_Angeles",
    "Toronto": "America/Toronto",
    "Vancouver": "America/Vancouver",
    "Singapore": "Asia/Singapore",
    "Sydney": "Australia/Sydney",
    "Lisbon": "Europe/Lisbon",
}
SLOT_TIMES = [time(10, 0), time(12, 0), time(15, 0), time(17, 0)]
SLOT_MINUTES, DAYS_AHEAD, CAPACITY = 60, 14, 2


CITY_TZ |= dict.fromkeys(("Sharjah", "Ajman", "Ras Al Khaimah", "Fujairah"), "Asia/Dubai")
CITY_TZ |= dict.fromkeys(
    ("Miami", "Boston", "Atlanta", "Orlando", "Philadelphia"), "America/New_York"
)
CITY_TZ |= dict.fromkeys(("Dallas", "Austin", "San Antonio", "Nashville"), "America/Chicago")
CITY_TZ |= dict.fromkeys(
    ("San Francisco", "San Diego", "Seattle", "Las Vegas"), "America/Los_Angeles"
)
CITY_TZ |= {
    "Denver": "America/Denver",
    "Phoenix": "America/Phoenix",
    "Melbourne": "Australia/Melbourne",
    "Brisbane": "Australia/Brisbane",
    "Perth": "Australia/Perth",
    "Adelaide": "Australia/Adelaide",
}


def tz_for(city: str | None) -> ZoneInfo:
    """The city's own time. For a city not listed, the company's time zone (the demo data's
    other cities are all in India)."""
    known = CITY_TZ.get(city or "")
    return ZoneInfo(known or ("Asia/Kolkata" if is_demo() else profile().timezone))


def label(dt: datetime, city: str | None) -> str:
    local = dt.astimezone(tz_for(city))
    hour = local.strftime("%I").lstrip("0")
    mins = "" if local.minute == 0 else local.strftime(":%M")
    return f"{local:%A} {local.day} {local:%B}, {hour}{mins} {local:%p}"


async def rules(db: AsyncSession) -> tuple[set[int], list[time], int]:
    """When this company shows homes: weekdays (Monday is 0), start times, visits at a time."""
    row = await db.get(Setting, "visit_rules")
    v = row.value if row and isinstance(row.value, dict) else {}
    days = {int(d) for d in v.get("weekdays", [])} or {0, 1, 2, 3, 4, 5}
    times = [time.fromisoformat(t) for t in v.get("times", [])] or SLOT_TIMES
    return days, times, int(v.get("per_slot") or CAPACITY)


def check_rules(v: Any) -> dict[str, Any]:
    """A clean copy of what an administrator entered, or ValueError."""
    try:
        days = sorted({int(d) for d in v["weekdays"]})
        times = sorted({time.fromisoformat(str(t)).strftime("%H:%M") for t in v["times"]})
        per = int(v["per_slot"])
    except (KeyError, TypeError, ValueError):
        raise ValueError("Enter weekdays, times like 10:00, and visits at a time") from None
    if not days or not set(days) <= set(range(7)) or not 1 <= len(times) <= 12:
        raise ValueError("Choose at least one day and between 1 and 12 times")
    if not 1 <= per <= 50:
        raise ValueError("Visits at a time must be between 1 and 50")
    return {"weekdays": days, "times": times, "per_slot": per}


async def rules_changed(db: AsyncSession) -> None:
    """Drop future times nobody has taken; the new rules fill them in when next asked for."""
    taken = select(SiteVisit.slot_id).where(SiteVisit.slot_id.is_not(None))
    asked = select(SiteVisit.requested_slot_id).where(SiteVisit.requested_slot_id.is_not(None))
    await db.execute(
        delete(VisitSlot).where(
            VisitSlot.starts_at > datetime.now(UTC),
            VisitSlot.booked == 0,
            VisitSlot.id.not_in(taken),
            VisitSlot.id.not_in(asked),
        )
    )


async def ensure_slots(db: AsyncSession, project: Project, today: date | None = None) -> None:
    days, times, capacity = await rules(db)
    tz = tz_for(project.city)
    start = today or datetime.now(tz).date()
    have = set(
        (
            await db.scalars(
                select(VisitSlot.starts_at).where(
                    VisitSlot.project_id == project.id,
                    VisitSlot.starts_at >= datetime.combine(start, time(0), tz),
                )
            )
        ).all()
    )
    new = []
    for d in range(1, DAYS_AHEAD + 1):
        day = start + timedelta(days=d)
        if day.weekday() not in days:
            continue
        for t in times:
            starts = datetime.combine(day, t, tz).astimezone(UTC)
            if starts not in have:
                new.append(
                    {
                        "id": uuid.uuid4(),
                        "project_id": project.id,
                        "starts_at": starts,
                        "ends_at": starts + timedelta(minutes=SLOT_MINUTES),
                        "capacity": capacity,
                        "booked": 0,
                        # generated in demo mode: a demonstration slot, not a real diary entry
                        "synthetic": is_demo(),
                    }
                )
    if new:  # two calls may open the same diary at once
        await db.execute(insert(VisitSlot).values(new).on_conflict_do_nothing())
    await db.flush()


DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def matches_hint(starts_at: datetime, hint: str, city: str | None) -> bool:
    """Does a slot fit what the buyer asked for ("this weekend", "tomorrow morning",
    "Saturday evening")? Every part named must fit."""
    h = hint.lower()
    local = starts_at.astimezone(tz_for(city))
    ok = True
    named_day = next((i for i, d in enumerate(DAYS) if d in h or d[:3] == h[:3]), None)
    if named_day is not None:
        ok &= local.weekday() == named_day
    if "weekend" in h:
        ok &= local.weekday() >= 5
    if "tomorrow" in h:
        ok &= local.date() == (datetime.now(tz_for(city)).date() + timedelta(days=1))
    if "morning" in h:
        ok &= local.hour < 12
    if "afternoon" in h:
        ok &= 12 <= local.hour < 16
    if "evening" in h:
        ok &= local.hour >= 15
    return bool(ok)


async def open_slots(
    db: AsyncSession, project: Project, *, limit: int = 6, day_hint: str | None = None
) -> list[VisitSlot]:
    await ensure_slots(db, project)
    rows = list(
        await db.scalars(
            select(VisitSlot)
            .where(
                VisitSlot.project_id == project.id,
                VisitSlot.starts_at > datetime.now(UTC),
                VisitSlot.booked < VisitSlot.capacity,
            )
            .order_by(VisitSlot.starts_at)
            .limit(60)
        )
    )
    if day_hint:
        want = [s for s in rows if matches_hint(s.starts_at, day_hint, project.city)]
        rows = want or rows
    picked, days = [], set()
    for s in rows:  # spread over several days
        d = s.starts_at.astimezone(tz_for(project.city)).date()
        if len([x for x in picked if x[1] == d]) < 2:
            picked.append((s, d))
            days.add(d)
        if len(picked) >= limit:
            break
    return [s for s, _ in picked]


class VisitError(ValueError):
    pass


async def book(
    db: AsyncSession,
    lead: Lead,
    prop: Property,
    slot_id: uuid.UUID,
    *,
    actor: str = "ai",
    notes: str | None = None,
    data_source: str = "client",
) -> SiteVisit:
    slot = await db.scalar(select(VisitSlot).where(VisitSlot.id == slot_id).with_for_update())
    if slot is None or slot.project_id != prop.project_id:
        raise VisitError("That time is not offered for this property")
    if slot.booked >= slot.capacity or slot.starts_at <= datetime.now(UTC):
        raise VisitError("That time was just taken; please choose another")
    existing = await db.scalar(
        select(SiteVisit).where(
            SiteVisit.lead_id == lead.id,
            SiteVisit.property_id == prop.id,
            SiteVisit.status.in_(OPEN_VISIT_STATUSES),
        )
    )
    if existing:
        raise VisitError("A visit to this property is already booked for this caller")
    slot.booked += 1
    agent = await crm.assign(db, lead, city=prop.city)
    await db.execute(
        update(VisitOffer)
        .where(
            VisitOffer.lead_id == lead.id,
            VisitOffer.property_id == prop.id,
            VisitOffer.response.in_(["offered", "accepted"]),
        )
        .values(response="booked")
    )
    visit = SiteVisit(lead_id=lead.id, property_id=prop.id, data_source=data_source)
    db.add(visit)
    visit.project_id, visit.slot_id, visit.scheduled_at = prop.project_id, slot.id, slot.starts_at
    visit.status, visit.created_by = "requested", actor
    visit.demo_booking = is_demo()
    visit.assigned_to = agent.id if agent else None
    visit.notes = notes or visit.notes
    crm.prefs(lead).site_visit_interest = True
    await crm.link_property(db, lead, prop.id, "visit")
    await crm.advance(db, lead, "site_visit_scheduled", actor=actor)
    await crm.event(
        db,
        lead,
        "visit",
        f"Visit requested: {prop.name}, {label(slot.starts_at, prop.city)}",
        actor=actor,
        property_id=prop.id,
    )
    await db.flush()
    return visit


async def offer(
    db: AsyncSession,
    lead: Lead,
    prop: Property | None,
    response: str,
    *,
    actor: str = "ai",
    call_id: uuid.UUID | None = None,
) -> VisitOffer:
    """Record that a visit was offered, accepted or declined on the call (no time booked)."""
    q = select(VisitOffer).where(
        VisitOffer.lead_id == lead.id, VisitOffer.response.in_(["offered", "accepted"])
    )
    if prop:
        q = q.where(VisitOffer.property_id == prop.id)
    row = await db.scalar(q.order_by(VisitOffer.created_at.desc()).limit(1))
    if row is None:
        row = VisitOffer(
            lead_id=lead.id,
            property_id=prop.id if prop else None,
            call_id=call_id,
            response=response,
        )
        db.add(row)
    elif not (row.response == "accepted" and response == "offered"):
        row.response = response
    if response == "accepted":
        crm.prefs(lead).site_visit_interest = True
    if response != "declined":
        await crm.advance(db, lead, "site_visit_interested", actor=actor)
    await crm.event(
        db,
        lead,
        "visit",
        f"Visit {response}" + (f": {prop.name}" if prop else ""),
        actor=actor,
        property_id=prop.id if prop else None,
        call_id=call_id,
    )
    await db.flush()
    return row


async def _slot(db: AsyncSession, slot_id: uuid.UUID, prop: Property) -> VisitSlot:
    """Lock a slot and check it can take one more visit."""
    slot = await db.scalar(select(VisitSlot).where(VisitSlot.id == slot_id).with_for_update())
    if (
        slot is None
        or slot.project_id != prop.project_id
        or slot.booked >= slot.capacity
        or slot.starts_at <= datetime.now(UTC)
    ):
        raise VisitError("That time is not available")
    return slot


async def _free(db: AsyncSession, slot_id: uuid.UUID | None) -> None:
    if slot_id:
        slot = await db.scalar(select(VisitSlot).where(VisitSlot.id == slot_id).with_for_update())
        if slot and slot.booked > 0:
            slot.booked -= 1


async def request_new_time(
    db: AsyncSession, visit: SiteVisit, prop: Property, slot_id: uuid.UUID, *, actor: str
) -> SiteVisit:
    """The buyer asks for another time. The new slot is held; staff must confirm it. Until
    then the original time stands on record."""
    if visit.status not in OPEN_VISIT_STATUSES:
        raise VisitError("This visit can no longer be changed")
    slot = await _slot(db, slot_id, prop)
    await _free(db, visit.requested_slot_id)
    slot.booked += 1
    visit.requested_slot_id, visit.status = slot.id, "reschedule_requested"
    await crm.event(
        db,
        visit.lead,
        "visit",
        f"New visit time asked for: {label(slot.starts_at, prop.city)}",
        actor=actor,
        property_id=prop.id,
    )
    await db.flush()
    return visit


async def confirm(db: AsyncSession, visit: SiteVisit, member: TeamMember) -> SiteVisit:
    """Staff confirm a visit. `member` must be the signed-in user: the database checks it
    against the session and writes the audit entry."""
    if visit.status not in ("requested", "reschedule_requested"):
        raise VisitError("Only a requested visit can be confirmed")
    if visit.requested_slot_id:
        new = await db.get(VisitSlot, visit.requested_slot_id)
        await _free(db, visit.slot_id)
        visit.slot_id, visit.scheduled_at = new.id, new.starts_at
        visit.requested_slot_id = None
    visit.status = "confirmed"
    visit.confirmed_by_user_id, visit.confirmed_at = member.id, datetime.now(UTC)
    await crm.event(
        db,
        visit.lead,
        "visit",
        f"Visit confirmed for "
        f"{label(visit.scheduled_at, visit.property.city if visit.property else None)}",
        actor=f"staff:{member.full_name}",
        property_id=visit.property_id,
    )
    await db.flush()
    return visit


async def move(
    db: AsyncSession, visit: SiteVisit, prop: Property, slot_id: uuid.UUID, member: TeamMember
) -> SiteVisit:
    """Staff move a visit. A confirmed visit stays confirmed, now by this member."""
    if visit.status not in OPEN_VISIT_STATUSES:
        raise VisitError("This visit can no longer be changed")
    slot = await _slot(db, slot_id, prop)
    await _free(db, visit.slot_id)
    await _free(db, visit.requested_slot_id)
    slot.booked += 1
    visit.slot_id, visit.scheduled_at, visit.requested_slot_id = slot.id, slot.starts_at, None
    if visit.status == "confirmed":
        visit.confirmed_by_user_id, visit.confirmed_at = member.id, datetime.now(UTC)
    else:
        visit.status = "requested"
    await crm.event(
        db,
        visit.lead,
        "visit",
        f"Visit moved to {label(slot.starts_at, prop.city)}",
        actor=f"staff:{member.full_name}",
        property_id=prop.id,
    )
    await db.flush()
    return visit


NEXT = {
    "requested": {"cancelled"},
    "reschedule_requested": {"cancelled"},
    "confirmed": {"completed", "no_show", "cancelled"},
    "no_show": {"cancelled"},
    "completed": set(),
    "cancelled": set(),
}


async def set_status(db: AsyncSession, visit: SiteVisit, status: str, *, actor: str) -> SiteVisit:
    """Close a visit (completed, no-show, cancelled). Confirming goes through confirm()."""
    if status not in NEXT.get(visit.status, set()):
        raise VisitError(
            f"A visit that is {visit.status.replace('_', ' ')} cannot become "
            f"{status.replace('_', ' ')}"
        )
    if status == "cancelled":
        await _free(db, visit.slot_id if visit.status != "no_show" else None)
        await _free(db, visit.requested_slot_id)
        visit.requested_slot_id = None
    visit.status = status
    lead = visit.lead
    await crm.event(
        db,
        lead,
        "visit",
        f"Visit {status.replace('_', ' ')}",
        actor=actor,
        property_id=visit.property_id,
    )
    if status == "completed":
        await crm.advance(db, lead, "site_visit_completed", actor=actor)
        await crm.add_follow_up(
            db,
            lead,
            "visit_follow_up",
            note="Call after the site visit",
            due_at=datetime.now(UTC) + timedelta(days=1),
            created_by=actor,
        )
    elif status == "no_show":
        await crm.add_follow_up(
            db,
            lead,
            "callback",
            note="Missed the site visit: call to arrange another time",
            due_at=datetime.now(UTC) + timedelta(hours=4),
            created_by=actor,
        )
    await db.flush()
    return visit


def describe(visit: SiteVisit) -> dict:
    """Status as staff and the agent should state it, with the demo label where it applies."""
    confirmed = visit.status == "confirmed"
    return {
        "status": visit.status,
        "demo_booking": bool(visit.demo_booking),
        "confirmed_by_team": confirmed or visit.status in ("completed", "no_show"),
        "note": (
            "Demo booking: not a real appointment."
            if visit.demo_booking
            else ("Waiting for the team to confirm." if not confirmed else None)
        ),
    }
