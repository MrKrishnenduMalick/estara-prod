"""Running the agent's tools and closing a call, whatever voice platform carried it.

Dograh reaches this through app/dograh/ (the locked eight-tool contract); the text demo calls
it directly. Every tool run is stored with its arguments, result and timing: that record is
the evidence the finished transcript is checked against."""

from __future__ import annotations

import json
import logging
import time
from collections import defaultdict, deque
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.crm import summary as summaries
from app.integrations import tool_registry
from app.models import Call, CallSummary, ToolCall
from app.settings import get_settings
from app.voice.tools import ToolContext

log = logging.getLogger("estara.voice")
MAX_RESULT_CHARS = 4000


_rate: dict[str, deque[float]] = defaultdict(deque)


def too_many(call_id: str) -> bool:
    """A looping model must not hammer the database: cap tool calls per call per minute."""
    q, t = _rate[call_id], time.monotonic()
    while q and t - q[0] > 60:
        q.popleft()
    if len(q) >= get_settings().tool_calls_per_minute:
        return True
    q.append(t)
    if len(_rate) > 5000:  # forget idle calls
        for k in [k for k, v in _rate.items() if not v or t - v[-1] > 600]:
            _rate.pop(k, None)
    return False


def _as_dict(v: Any) -> dict[str, Any]:
    if isinstance(v, dict):
        return v
    if isinstance(v, str):
        try:
            d = json.loads(v or "{}")
            return d if isinstance(d, dict) else {}
        except ValueError:
            return {}
    return {}


async def run_tool(
    db: AsyncSession,
    call: Call,
    tool_call_id: str,
    name: str,
    args: dict[str, Any],
    *,
    actor: str = "ai",
) -> dict[str, Any]:
    """Idempotent: the same tool-call id returns the stored answer."""
    stored = await db.scalar(
        select(ToolCall).where(
            ToolCall.external_call_id == call.external_call_id,
            ToolCall.tool_call_id == tool_call_id,
        )
    )
    if stored is not None:
        return stored.result
    started = time.perf_counter()
    result: dict[str, Any]
    if too_many(call.external_call_id):
        result, ok = (
            {
                "status": "error",
                "message": "Too many lookups on this call.",
                "instruction": "Stop calling tools for a moment. Offer a callback.",
            },
            False,
        )
    else:
        try:
            async with db.begin_nested():
                result, ok = await tool_registry.dispatch(
                    ToolContext(db, call, actor),
                    tool_registry.internal_name_for(name) or name,
                    args,
                )
        except Exception:
            log.exception("tool %s failed", name)
            result = {
                "status": "error",
                "message": "Could not complete that just now.",
                "instruction": "Apologise briefly, offer a callback, and say the team "
                "will confirm.",
            }
            ok = False
    result = _jsonable(result)
    db.add(
        ToolCall(
            external_call_id=call.external_call_id,
            tool_call_id=tool_call_id,
            tool_name=name,
            arguments=_jsonable(args),
            result=result,
            ok=ok,
            duration_ms=int((time.perf_counter() - started) * 1000),
        )
    )
    return result


def _jsonable(v: Any) -> Any:
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    if isinstance(v, list | tuple):
        return [_jsonable(x) for x in v]
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, datetime):
        return v.isoformat()
    return v


# Dropped first, in this order, when a result is too long for a voice agent to use quickly.
_LESS_IMPORTANT = (
    "decision_trail",
    "requirements_saved",
    "previous_objections",
    "corrections",
    "last_interaction",
    "compared_to_others",
    "talking_point",
    "budget_rule",
    "cap_text",
    "advantages",
    "amenities",
    "connectivity",
    "landmarks",
    "note",
)


def _without(v: Any, key: str) -> Any:
    if isinstance(v, dict):
        return {k: _without(x, key) for k, x in v.items() if k != key}
    if isinstance(v, list):
        return [_without(x, key) for x in v]
    return v


# Never shortened: "the third one" must mean the same home to Tara and to the engine.
_KEEP_WHOLE = {"shortlist", "slots"}


def _shorter_lists(v: Any, n: int) -> Any:
    if isinstance(v, dict):
        return {k: (x if k in _KEEP_WHOLE else _shorter_lists(x, n)) for k, x in v.items()}
    if isinstance(v, list):
        return [_shorter_lists(x, n) for x in v[:n]]
    return v


def encode(result: dict[str, Any]) -> str:
    """Always valid JSON, at most MAX_RESULT_CHARS: less important fields go first, then lists
    get shorter. (Cutting the text instead would hand the agent broken JSON.)"""

    def dump(v: Any) -> str:
        return json.dumps(v, ensure_ascii=False, separators=(",", ":"))

    text = dump(result)
    for key in _LESS_IMPORTANT:
        if len(text) <= MAX_RESULT_CHARS:
            return text
        result = _without(result, key)
        text = dump(result)
    for n in (3, 2, 1):
        if len(text) <= MAX_RESULT_CHARS:
            return text
        result = _shorter_lists(result, n)
        text = dump(result)
    if len(text) <= MAX_RESULT_CHARS:
        return text
    return dump(
        {
            "status": result.get("status", "error"),
            "message": "The answer was too long; ask the caller to narrow it down.",
        }
    )


async def transfer_progress(db: AsyncSession, call: Call, status: str, dest: str | None) -> None:
    """The voice platform reports that it began forwarding the call. That is not yet a
    confirmed connection."""
    from app.models import TransferEvent

    event = await db.scalar(
        select(TransferEvent)
        .where(TransferEvent.call_id == call.id, TransferEvent.status == "requested")
        .order_by(TransferEvent.created_at.desc())
        .limit(1)
    )
    if event is None:
        event = TransferEvent(
            call_id=call.id,
            lead_id=call.lead_id,
            reason="transfer started by the assistant",
            status="requested",
        )
        db.add(event)
    event.status = status
    event.destination = dest or event.destination
    event.detail = "The call is being forwarded (not yet confirmed as connected)."


async def settle_transfers(db: AsyncSession, call: Call, ended_reason: str) -> None:
    """At the end of the call: a forwarded call is recorded as transferred; a requested
    transfer that never happened is marked failed and gets a callback, so nobody is lost."""
    from app.crm import service as crm
    from app.models import Lead, TransferEvent
    from app.notify import notify

    events = list(
        await db.scalars(
            select(TransferEvent).where(
                TransferEvent.call_id == call.id,
                TransferEvent.status.in_(["requested", "forwarding"]),
            )
        )
    )
    forwarded = "forward" in ended_reason.lower() or "transfer" in ended_reason.lower()
    for ev in events:
        if forwarded and ev.status == "forwarding":
            ev.status = "transferred"
            ev.detail = f"Call ended with '{ended_reason}' (forwarded)."
            continue
        ev.status = "failed"
        ev.detail = f"No completed transfer (call ended: {ended_reason or 'unknown'})."
        lead = await db.get(Lead, ev.lead_id) if ev.lead_id else None
        if lead is not None and ev.follow_up_id is None:
            task = await crm.add_follow_up(
                db,
                lead,
                "callback",
                note=f"Transfer did not complete: {ev.reason}",
                due_at=datetime.now(UTC),
                created_by="system",
            )
            await db.flush()
            ev.follow_up_id = task.id
            await notify(
                db,
                "handoff_failed",
                f"Transfer failed: {lead.full_name or 'buyer'}",
                f"Call back: {ev.reason}",
                lead=lead,
            )


_GUIDANCE = {
    "constraints",
    "how_to_use",
    "hint",
    "instruction",
    "grounding",
    "missing_information",
    "confirm_assumption",
    "decision_trail",
    "message",
    "removed_unsupported_claims",
    "understood",
    "disclosure",
    "note",
}


def _without_guidance(v: Any) -> Any:
    if isinstance(v, dict):
        return {k: _without_guidance(x) for k, x in v.items() if k not in _GUIDANCE}
    if isinstance(v, list):
        return [_without_guidance(x) for x in v]
    return v


async def audit_call(db: AsyncSession, call: Call) -> list[dict[str, Any]]:
    """Check what the assistant said against this call's records and tool results. The
    voice model speaks freely, so this cannot stop a wrong sentence; it flags the call."""
    from app.engine import validate as V
    from app.models import Lead, LeadProperty, Property, SiteVisit
    from app.notify import notify

    ev = V.Evidence()
    for r in await db.scalars(
        select(ToolCall).where(ToolCall.external_call_id == call.external_call_id)
    ):
        # Facts only: guidance text ("don't offer anything above...") is not evidence.
        facts = _without_guidance(r.result or {})
        ev.texts.append(json.dumps(facts, default=str, ensure_ascii=False))
    codes = {x.get("code") for x in (call.state or {}).get("shortlist", [])}
    ids = []
    if call.lead_id:
        ids = list(
            await db.scalars(
                select(LeadProperty.property_id).where(LeadProperty.lead_id == call.lead_id)
            )
        )
        ev.visit_status = await db.scalar(
            select(SiteVisit.status)
            .where(SiteVisit.lead_id == call.lead_id)
            .order_by(SiteVisit.created_at.desc())
            .limit(1)
        )
    props = await db.scalars(
        select(Property).where(Property.id.in_(ids) | Property.property_code.in_(codes - {None}))
    )
    for p in props:
        ev.add_property(p)
    found = V.audit_transcript(call.transcript or "", ev)
    call.state = {**(call.state or {}), "audit": {"checked": True, "flags": found}}
    if found:
        lead = await db.get(Lead, call.lead_id) if call.lead_id else None
        await notify(
            db,
            "unsupported_claim",
            "A call needs a fact check",
            f'The agent said something our records do not support: "{found[0]["said"][:160]}"',
            lead=lead,
        )
    return found


async def write_summary(db: AsyncSession, call: Call) -> CallSummary:
    text, structured = await summaries.build(db, call)
    row = await db.get(CallSummary, call.id)
    if row is None:
        row = CallSummary(call_id=call.id)
        db.add(row)
    row.summary, row.structured, row.source = text, structured, "backend"
    return row
