"""The structured record of a call, and what the salesperson should do next.

Everything is assembled from stored facts: tool calls, the buyer's requirements with their
source, the matching engine, concerns, visits and the transcript. Each statement keeps its
origin, and each indicator says how it was reached. The optional language-model reading
(intel/extract.py) only adds quotations that were checked against the transcript."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import vocab, workspace
from app.crm import service as crm
from app.db import workspace_of
from app.dograh.handlers import GUIDANCE, HUMAN_CATEGORIES
from app.intel import extract
from app.memory import service as memory
from app.models import (
    BuyerRequirement,
    Call,
    CallIntelligence,
    Concern,
    FollowUp,
    Lead,
    LeadEvent,
    LeadProperty,
    Property,
    RecommendedAction,
    SiteVisit,
    ToolCall,
    TranscriptSegment,
)
from app.money import USD_RATES, short_price
from app.properties import engine, evidence
from app.visits.service import label

VERSION = "call-intel-v1"

# ---------------------------------------------------------------- requirements

ROWS: list[tuple[str, str, str]] = [  # row, label, buyer-memory key
    ("budget", "Budget", "budget"),
    ("locations", "Preferred locations", "location"),
    ("alternatives", "Other locations they accept", "alternative_location"),
    ("property_type", "Property type", "property_type"),
    ("bedrooms", "Configuration", "bedrooms"),
    ("size", "Size", "min_area"),
    ("purpose", "Purpose", "purpose"),
    ("possession", "Possession", "possession_by"),
    ("timeline", "Purchase timeline", "timeline"),
    ("amenities", "Amenities", "amenity"),
    ("parking", "Parking", "parking"),
    ("floor", "Floor", "floor"),
    ("financing", "Financing", "financing"),
    ("down_payment", "Down payment", "down_payment"),
    ("family", "Household", "family"),
    ("decision_makers", "Who decides", ""),
    ("searches", "Already seen", "previous_searches"),
    ("competitors", "Also considering", "competitor"),
    ("other", "Other needs", "other"),
]


def _from_profile(lead: Lead) -> dict[str, Any]:
    p, t = crm.prefs(lead), crm.profile_text(lead)
    beds = t.get("bedrooms")
    return {
        "budget": t.get("budget"),
        "locations": t.get("locations"),
        "property_type": t.get("property_types"),
        "bedrooms": None if beds is None else ("Studio" if beds == "0" else f"{beds} bedrooms"),
        "size": f"{p.area_min:g} {p.area_unit or 'sqft'} or more" if p.area_min else None,
        "purpose": t.get("purpose"),
        "timeline": t.get("timeline"),
        "amenities": t.get("amenities"),
        "financing": t.get("financing"),
        "down_payment": f"{p.down_payment_pct}%"
        if p.down_payment_pct
        else (
            short_price(p.down_payment_amount, p.budget_currency or "USD")
            if p.down_payment_amount
            else None
        ),
        "family": f"{p.family_size} people" if p.family_size else None,
        "decision_makers": p.decision_makers,
    }


async def requirements(db: AsyncSession, lead: Lead) -> list[dict[str, Any]]:
    """One row per requirement: stated, inferred, unknown or conflicting. A guess is never
    shown as something the buyer said."""
    history = list(
        await db.scalars(
            select(BuyerRequirement)
            .where(BuyerRequirement.lead_id == lead.id)
            .order_by(BuyerRequirement.created_at)
        )
    )
    profile, out = _from_profile(lead), []
    for row, title, key in ROWS:
        mine = [r for r in history if key and r.key == key]
        if row == "possession":
            mine += [r for r in history if r.key == "ready_to_move"]
        active = [r for r in mine if r.status == "active"]
        stated = [r for r in active if r.source == "explicit"]
        guessed = [r for r in active if r.source == "inferred"]
        value, state, note = profile.get(row), "unknown", None
        if value is None and stated:
            value = ", ".join(_say(r) for r in stated)
        if value is not None:
            state = "stated"
            said = [r for r in mine if r.source == "explicit"]
            last = said[-1] if said else None
            if last is not None and last.actor in ("ai", "system") and last.call_id:
                values = list(dict.fromkeys(_say(r) for r in said if r.call_id == last.call_id))
                if len(values) > 1 and key not in memory.MULTI_VALUE_KEYS:
                    state = "conflicting"
                    note = "Heard on the same call: " + ", then ".join(values)
            if state == "stated" and len(said) > 1 and key not in memory.MULTI_VALUE_KEYS:
                before = _say(said[-2])
                if before != _say(said[-1]):
                    note = f"Changed from {before}"
            if guessed and state == "stated" and not stated and not said:
                state = "inferred"
        elif guessed:
            value, state = ", ".join(_say(r) for r in guessed), "inferred"
            note = "The agent's reading, not something the buyer said. Confirm it."
        source = (stated or guessed or [None])[-1]
        out.append(
            {
                "key": row,
                "label": title,
                "value": value,
                "state": state,
                "note": note,
                "must_have": any(r.priority == "mandatory" for r in stated),
                "call_id": str(source.call_id) if source and source.call_id else None,
                "at": source.created_at.isoformat() if source else None,
            }
        )
    return out


def _say(r: BuyerRequirement) -> str:
    if r.key == "ready_to_move":
        return "Ready to move in"
    if r.key == "parking":
        return "Needed"
    return str(r.value)


# ---------------------------------------------------------------- qualification


def _level(value: str, why: str, points: list[str] | None = None) -> dict[str, Any]:
    return {"level": value, "because": why, "evidence": points or []}


async def qualification(db: AsyncSession, lead: Lead) -> dict[str, Any]:
    """Eight indicators, each with the facts that produced it. No hidden score: the total is
    the published 100-point model in crm/scoring.py."""
    p = crm.prefs(lead)
    events = list(
        await db.scalars(
            select(LeadEvent)
            .where(LeadEvent.lead_id == lead.id, LeadEvent.kind == "buying_signal")
            .order_by(LeadEvent.created_at.desc())
            .limit(10)
        )
    )
    visits = list(await db.scalars(select(SiteVisit).where(SiteVisit.lead_id == lead.id)))
    barriers = list(
        await db.scalars(
            select(Concern)
            .where(Concern.lead_id == lead.id, Concern.status != "resolved")
            .order_by(Concern.created_at.desc())
            .limit(5)
        )
    )
    signals = [e.detail for e in events]
    live = [v for v in visits if v.status != "cancelled"]
    known = [
        n
        for n, ok in (
            ("location", bool(p.cities or p.localities)),
            ("type", bool(p.property_types)),
            ("bedrooms or size", p.bedrooms_min is not None or bool(p.area_min)),
            ("budget", bool(p.budget_amount)),
        )
        if ok
    ]
    if live or len(signals) >= 2:
        intent = _level(
            "high",
            "Asked for a visit" if live else f"{len(signals)} buying signals",
            signals[:4],
        )
    elif signals or p.purpose:
        intent = _level(
            "medium",
            "One buying signal" if signals else "Gave a purpose, no buying signal yet",
            signals[:4],
        )
    else:
        intent = _level("unknown", "No buying signal recorded yet")
    if p.budget_amount and p.financing in ("own_funds", "loan_approved"):
        money = _level("high", f"Budget given and {p.financing.replace('_', ' ')}")
    elif p.budget_amount:
        money = _level(
            "medium",
            "Budget given"
            + (
                f"; {p.financing.replace('_', ' ')}" if p.financing else "; financing not discussed"
            ),
        )
    else:
        money = _level("unknown", "No budget given")
    place = (
        _level("high", "Named the area: " + ", ".join(p.localities))
        if p.localities
        else _level("medium", "City only: " + ", ".join(p.cities))
        if p.cities
        else _level("unknown", "No location given")
    )
    clear = _level(
        "high" if len(known) == 4 else "medium" if len(known) >= 2 else "low",
        f"{len(known)} of 4 basics known" + (f": {', '.join(known)}" if known else ""),
    )
    t = p.timeline_months
    urgency = (
        _level("unknown", "No timeline given")
        if t is None
        else _level("high", f"Wants to buy within {t} month{'' if t == 1 else 's'}")
        if t <= 3
        else _level("medium", f"Wants to buy within {t} months")
        if t <= 9
        else _level("low", f"About {t} months away")
    )
    if live:
        v = sorted(live, key=lambda x: x.created_at)[-1]
        visit = _level("high", f"Visit {vocab.VISIT_LABELS[v.status].lower()}")
    elif p.site_visit_interest:
        visit = _level("medium", "Said they are open to a visit")
    elif p.site_visit_interest is False:
        visit = _level("low", "Did not want a visit")
    else:
        visit = _level("unknown", "Not discussed")
    decides = (
        _level("medium", f"Others decide too: {p.decision_makers}")
        if p.decision_makers
        else _level("unknown", "Nobody else mentioned; not confirmed they decide alone")
    )
    return {
        "indicators": [
            {"key": k, "label": name} | v
            for k, name, v in (
                ("intent", "Purchase intent", intent),
                ("budget", "Budget readiness", money),
                ("location", "Location clarity", place),
                ("requirements", "Requirement clarity", clear),
                ("urgency", "Timeline urgency", urgency),
                ("visit", "Site-visit interest", visit),
                ("decision", "Decision-makers", decides),
            )
        ],
        "barriers": [
            {
                "concern": c.text,
                "exact_words": c.exact_words,
                "category": c.category,
                "status": c.status,
                "id": str(c.id),
            }
            for c in barriers
        ],
        "score": lead.score,
        "temperature": lead.temperature,
        "factors": lead.score_factors,
        "how": "The score adds the factors shown, out of 100. Weights can be changed on the "
        "Lead scoring page. It describes what was said and done, not a prediction.",
    }


# ---------------------------------------------------------------- properties


def _open_budget(p: Property, b: engine.Buyer) -> dict[str, str]:
    """A flexible budget is not a limit, so it is compared, never failed."""
    if b.budget is None:
        return {"result": "unknown", "detail": "No budget given"}
    cur = (b.currency or p.currency).upper()
    price = p.price_amount
    if p.currency != cur:
        if cur not in USD_RATES:
            return {"result": "unknown", "detail": f"Price is in {p.currency}, budget in {cur}"}
        price = p.price_usd * USD_RATES[cur]
    what = f"price {short_price(p.price_amount, p.currency)}, budget {short_price(b.budget, cur)}"
    if price <= b.budget:
        return {"result": "pass", "detail": f"{what} (flexible)"}
    over = (price / b.budget - 1) * 100
    return {"result": "stretch", "detail": f"{what}: {over:.0f}% over a flexible budget"}


async def properties(db: AsyncSession, lead: Lead, call: Call | None = None) -> dict[str, Any]:
    """Every unit that came up, checked again now against the buyer's needs."""
    links = list(
        await db.scalars(
            select(LeadProperty)
            .where(LeadProperty.lead_id == lead.id)
            .order_by(LeadProperty.created_at.desc())
        )
    )
    b = await crm.buyer_for(db, lead)
    seen: dict[uuid.UUID, dict[str, Any]] = {}
    for lp in links:
        p: Property = lp.property
        row = seen.setdefault(p.id, {"p": p, "relations": [], "reasons": {}})
        row["relations"].append(lp.relation)
        if lp.reason:
            row["reasons"][lp.relation] = lp.reason
    out: dict[str, Any] = {"matched": [], "rejected": [], "discussed": []}
    for x in list(seen.values())[:20]:
        p = x["p"]
        c = engine.compliance(p, b)
        budget = next((k for k in c["checks"] if k["requirement"] == "within budget"), None)
        fresh = evidence.is_fresh(p)
        item = {
            "id": str(p.id),
            "unit_id": p.property_code,
            "name": p.name,
            "project_id": str(p.project_id) if p.project_id else None,
            "price": short_price(p.price_amount, p.currency, p.price_period),
            "availability": vocab.AVAILABILITY.get(p.availability, p.availability),
            "availability_confirmed": fresh,
            "availability_evidence": evidence.unit(p),
            "last_confirmed": p.verified_at.isoformat() if p.verified_at else None,
            "budget_fit": {"result": budget["result"], "detail": budget["evidence"]}
            if budget
            else _open_budget(p, b),
            "meets": [k["requirement"] for k in c["checks"] if k["result"] == "pass"]
            + c["preferences_met"],
            "does_not_meet": [
                f"{k['requirement']}: {k['evidence']}" for k in c["checks"] if k["result"] == "fail"
            ]
            + c["preferences_not_met"],
            "missing_information": [
                f"{k['requirement']}: {k['evidence']}"
                for k in c["checks"]
                if k["result"] == "unknown"
            ],
            "why": x["reasons"].get("rejected")
            if "rejected" in x["relations"]
            else x["reasons"].get("recommended"),
            "relations": sorted(set(x["relations"])),
        }
        group = (
            "rejected"
            if "rejected" in x["relations"]
            else "matched"
            if "recommended" in x["relations"] or "visit" in x["relations"]
            else "discussed"
        )
        out[group].append(item)
    out["searches"] = ((call.state or {}).get("match_log") or []) if call else []
    from app.models import KnowledgeDocument

    ids = {x["p"].project_id for x in seen.values()} - {None}
    units = set(seen)
    docs = await db.scalars(
        select(KnowledgeDocument).where(
            KnowledgeDocument.status == "verified",
            KnowledgeDocument.archived.is_(False),
            KnowledgeDocument.project_id.in_(ids) | KnowledgeDocument.property_id.in_(units),
        )
    )
    out["documents"] = [
        {"id": str(d.id), "title": d.title, "type": d.doc_type, "version": d.version} for d in docs
    ]
    return out


# ---------------------------------------------------------------- the conversation

_ASKS = re.compile(
    r"\?|^(what|when|where|which|who|why|how|is there|are there|can i|can you|do you|does|is it|"
    r"could|will)\b",
    re.I,
)
_PROMISE = re.compile(
    r"\b(i'll|i will|we'll|we will|the team will|someone (from the team )?will|"
    r"i've (asked|noted|requested))\b",
    re.I,
)


async def segments_of(db: AsyncSession, call: Call) -> list[dict[str, Any]]:
    rows = list(
        await db.scalars(
            select(TranscriptSegment)
            .where(TranscriptSegment.call_id == call.id)
            .order_by(TranscriptSegment.position)
        )
    )
    if rows:
        return [{"speaker": r.speaker, "text": r.text, "at_seconds": r.at_seconds} for r in rows]
    from app.dograh.completion import parse_transcript

    agent = re.escape(workspace.agent_name())
    text = re.sub(rf"^{agent}\s*:", "agent:", call.transcript or "", flags=re.M | re.I)
    return parse_transcript(text)


def _said(segments: list[dict[str, Any]], i: int) -> dict[str, Any]:
    s = segments[i]
    return {
        "line": i,
        "speaker": s["speaker"],
        "text": s["text"][:400],
        "at_seconds": s["at_seconds"],
    }


async def conversation(
    db: AsyncSession, call: Call, segments: list[dict[str, Any]], reading: dict[str, Any]
) -> dict[str, Any]:
    tools = list(
        await db.scalars(
            select(ToolCall)
            .where(ToolCall.external_call_id == call.external_call_id)
            .order_by(ToolCall.created_at)
        )
    )
    unanswered = list(
        await db.scalars(
            select(LeadEvent.detail).where(
                LeadEvent.call_id == call.id, LeadEvent.kind == "unanswered"
            )
        )
    )
    answered = {q["line"]: q["answered"] for q in reading.get("questions", [])}
    asked = sorted(
        {
            i
            for i, s in enumerate(segments)
            if s["speaker"] == "customer" and _ASKS.search(s["text"])
        }
        | answered.keys()
    )
    promised = sorted(
        {
            i
            for i, s in enumerate(segments)
            if s["speaker"] == "agent" and _PROMISE.search(s["text"])
        }
        | {x["line"] for x in reading.get("promises", [])}
    )
    ids: list[str] = []
    for t in tools:
        for e in (t.result or {}).get("evidence") or []:
            if e not in ids:
                ids.append(e)
    return {
        "customer_questions": [
            _said(segments, i) | {"answered": answered.get(i)} for i in asked[:30]
        ],
        "commitments": [_said(segments, i) for i in promised[:20]],
        "unresolved_questions": list(dict.fromkeys(unanswered)),
        "moments": [
            _said(segments, m["line"]) | {"why": m["why"][:300], "from": "language model"}
            for m in reading.get("moments", [])[:5]
        ],
        "tools": [
            {
                "tool": t.tool_name,
                "ok": t.ok,
                "status": (t.result or {}).get("status"),
                "ms": t.duration_ms,
                "at_seconds": round((t.created_at - call.started_at).total_seconds(), 1),
            }
            for t in tools
        ],
        "evidence": ids[:60],
        "lines": len(segments),
    }


# ---------------------------------------------------------------- what to do next


def _action(
    key: str,
    kind: str,
    title: str,
    reason: str,
    priority: int,
    evidence_: list[Any] | None = None,
    due: datetime | None = None,
) -> dict[str, Any]:
    return {
        "dedupe_key": key[:80],
        "kind": kind,
        "title": title[:300],
        "reason": reason,
        "priority": priority,
        "evidence": evidence_ or [],
        "due_at": due,
    }


async def next_actions(
    db: AsyncSession, lead: Lead, call: Call | None, data: dict[str, Any]
) -> list[dict[str, Any]]:
    """Fixed rules, each naming the fact that triggered it."""
    out: list[dict[str, Any]] = []
    now = datetime.now(UTC)
    who = lead.full_name or "the caller"
    p = crm.prefs(lead)
    flags = data.get("unsupported_claims") or []
    if flags and call:
        out.append(
            _action(
                f"claims:{call.id}",
                "correct_information",
                f"Correct what {who} was told",
                "The agent said something on the call that your records do not support.",
                100,
                [f["said"] for f in flags[:3]],
                now,
            )
        )
    for v in await db.scalars(
        select(SiteVisit).where(
            SiteVisit.lead_id == lead.id,
            SiteVisit.status.in_(["requested", "reschedule_requested"]),
        )
    ):
        name = v.property.name if v.property else "the project"
        when = label(v.scheduled_at, v.property.city if v.property else None)
        out.append(
            _action(
                f"visit:{v.id}:{v.status}",
                "confirm_visit",
                f"Confirm the visit to {name}, {when}",
                "The buyer asked for this visit and nobody has confirmed it. Only staff can."
                if v.status == "requested"
                else "The buyer asked to move this visit. Confirm or suggest another time.",
                95,
                [f"visit:{v.id}"],
                now,
            )
        )
    tasks = list(
        await db.scalars(
            select(FollowUp).where(
                FollowUp.lead_id == lead.id, FollowUp.status.in_(["open", "in_progress"])
            )
        )
    )
    back = next((t for t in tasks if t.kind == "callback"), None)
    if back:
        out.append(
            _action(
                f"callback:{back.id}",
                "call_back",
                f"Call {who} back" + (f" {back.preferred_time}" if back.preferred_time else ""),
                f"They asked for a person: {back.note or 'no reason given'}.",
                90,
                [f"task:{back.id}"],
                back.due_at,
            )
        )
    for q in (data.get("conversation") or {}).get("unresolved_questions", [])[:3]:
        out.append(
            _action(
                f"question:{abs(hash_text(q))}",
                "answer_question",
                f'Answer their question: "{q[:160]}"',
                "The agent had no confirmed answer and said the team would check.",
                80,
                [q],
                now + timedelta(days=1),
            )
        )
    concerns = list(
        await db.scalars(
            select(Concern)
            .where(Concern.lead_id == lead.id, Concern.status != "resolved")
            .order_by(Concern.created_at.desc())
            .limit(4)
        )
    )
    for c in concerns:
        words = f'They said: "{(c.exact_words or c.text)[:200].rstrip(".")}".'
        if c.category == "payment_plan":
            out.append(
                _action(
                    f"concern:{c.id}",
                    "send_financing",
                    "Send the approved payment and financing information",
                    words + " The agent may not improvise payment terms.",
                    75,
                    [f"concern:{c.id}"],
                )
            )
        elif c.needs_human:
            out.append(
                _action(
                    f"concern:{c.id}",
                    "involve_senior",
                    f"Have a senior salesperson call {who} about {c.category.replace('_', ' ')}",
                    words + " It was marked as needing a person.",
                    78,
                    [f"concern:{c.id}"],
                )
            )
        else:
            out.append(
                _action(
                    f"concern:{c.id}",
                    "address_objection",
                    f"Address their concern about {c.category.replace('_', ' ')}",
                    f"{words} {GUIDANCE[c.category]}",
                    60,
                    [f"concern:{c.id}"],
                )
            )
    if p.budget_amount is None:
        out.append(
            _action(
                "budget",
                "clarify_budget",
                f"Find out {who}'s budget",
                "No budget was given, so units cannot be matched properly.",
                55,
            )
        )
    for r in data.get("requirements") or []:
        if r["state"] == "conflicting":
            out.append(
                _action(
                    f"conflict:{r['key']}:{call.id if call else ''}",
                    "clarify",
                    f"Confirm their {r['label'].lower()}",
                    f"{r['note']}. The latest value is being used.",
                    65,
                )
            )
    good = [m for m in (data.get("properties") or {}).get("matched", []) if not m["does_not_meet"]]
    visiting = await db.scalar(
        select(SiteVisit.id)
        .where(SiteVisit.lead_id == lead.id, SiteVisit.status != "cancelled")
        .limit(1)
    )
    if good and not visiting:
        out.append(
            _action(
                f"arrange:{good[0]['unit_id']}",
                "arrange_visit",
                f"Offer a visit to {good[0]['name']}",
                "It meets what they asked for and no visit has been requested.",
                70 if lead.temperature == "hot" else 50,
                [good[0]["availability_evidence"]],
            )
        )
    if good and (lead.email or lead.phone):
        out.append(
            _action(
                f"send:{good[0]['unit_id']}",
                "send_details",
                f"Send the approved details for {good[0]['name']}",
                "It was matched on the call"
                + (f": {good[0]['why']}" if good[0]["why"] else "")
                + ".",
                45,
                [good[0]["availability_evidence"]],
            )
        )
    later = next((t for t in tasks if t.kind == "follow_up" and t.due_at and t.due_at > now), None)
    if later:
        out.append(
            _action(
                f"later:{later.id}",
                "follow_up",
                f"Follow up on {later.due_at:%A %d %B}",
                f"The buyer chose this date ({later.preferred_time or 'no wording kept'}).",
                40,
                [f"task:{later.id}"],
                later.due_at,
            )
        )
    return sorted(out, key=lambda a: -a["priority"])[:10]


def hash_text(s: str) -> int:
    import zlib

    return zlib.crc32(s.strip().lower().encode())


async def refresh_actions(
    db: AsyncSession, lead: Lead, call: Call | None, data: dict[str, Any]
) -> None:
    """Add new recommendations, drop open ones that no longer apply, and leave every decision
    a person already made alone."""
    wanted = {a["dedupe_key"]: a for a in await next_actions(db, lead, call, data)}
    have = {
        r.dedupe_key: r
        for r in await db.scalars(
            select(RecommendedAction).where(RecommendedAction.lead_id == lead.id)
        )
    }
    for key, a in wanted.items():
        row = have.get(key)
        if row is None:
            db.add(RecommendedAction(lead_id=lead.id, call_id=call.id if call else None, **a))
        elif row.status == "open":
            row.title, row.reason, row.priority = a["title"], a["reason"], a["priority"]
            row.evidence, row.due_at = a["evidence"], a["due_at"]
    for key, row in have.items():
        if row.status == "open" and key not in wanted:
            row.status = "obsolete"
        elif row.status == "obsolete" and key in wanted:
            row.status = "open"
    await db.flush()


# ---------------------------------------------------------------- the record


async def _add_concerns(
    db: AsyncSession,
    lead: Lead,
    call: Call,
    segments: list[dict[str, Any]],
    reading: dict[str, Any],
) -> None:
    """Objections the reading found that the agent did not log during the call."""
    known = [
        extract._norm(c.exact_words or c.text)
        for c in await db.scalars(select(Concern).where(Concern.call_id == call.id))
    ]
    for o in reading.get("objections", []):
        said = segments[o["line"]]["text"]
        q = extract._norm(said)
        if any(q in k or k in q for k in known if k):
            continue
        known.append(q)
        before = segments[o["line"] - 1]["text"][:300] if o["line"] else None
        db.add(
            Concern(
                lead_id=lead.id,
                call_id=call.id,
                text=o["summary"][:1000],
                exact_words=said[:2000],
                context=f"After the agent said: {before}" if before else None,
                category=o["category"],
                status="answered" if o["settled"] else "open",
                needs_human=o["category"] in HUMAN_CATEGORIES and not o["settled"],
                recommended_response=GUIDANCE[o["category"]],
                source="transcript",
            )
        )
    await db.flush()


async def for_call(db: AsyncSession, call: Call, *, use_llm: bool = True) -> CallIntelligence:
    """Build (or rebuild) the record for one call."""
    await db.flush()
    lead = await memory.resolve(db, await db.get(Lead, call.lead_id)) if call.lead_id else None
    segments = await segments_of(db, call)
    if segments and not await db.scalar(
        select(TranscriptSegment.id).where(TranscriptSegment.call_id == call.id).limit(1)
    ):
        db.add_all(
            TranscriptSegment(call_id=call.id, position=i, **s) for i, s in enumerate(segments)
        )
    reading: dict[str, Any] = {}
    status, request_id = "not_used", None
    allowed = workspace.setting("llm_call_analysis", True)
    if use_llm and allowed and len(segments) >= 2 and call.provider != "simulated":
        reading, status, request_id = await extract.read(workspace_of(db), call.id, segments)
    elif not allowed:
        status = "switched_off"
    if lead is not None:
        await _add_concerns(db, lead, call, segments, reading)
        await crm.rescore(db, lead)
    data: dict[str, Any] = {
        "conversation": await conversation(db, call, segments, reading),
        "unsupported_claims": ((call.state or {}).get("audit") or {}).get("flags") or [],
        "fact_check": "done"
        if ((call.state or {}).get("audit") or {}).get("checked")
        else "not possible: no transcript",
        "language_model": {
            "status": status,
            **(
                {
                    "model": reading["model"],
                    "unverified_items_dropped": reading["dropped_unverified"],
                }
                if reading
                else {}
            ),
        },
    }
    if lead is not None:
        data |= {
            "requirements": await requirements(db, lead),
            "qualification": await qualification(db, lead),
            "properties": await properties(db, lead, call),
        }
        await refresh_actions(db, lead, call, data)
    row = await db.get(CallIntelligence, call.id)
    if row is None:
        row = CallIntelligence(call_id=call.id, version=VERSION)
        db.add(row)
    row.lead_id, row.version, row.data = lead.id if lead else None, VERSION, data
    row.unsupported_claims = len(data["unsupported_claims"])
    row.llm_status, row.llm_request_id, row.built_at = status, request_id, datetime.now(UTC)
    await db.flush()
    return row
