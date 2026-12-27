"""Market rules and call policy: what is disclosed, when a handover is offered, how long a
call may run. The wording is a starting point, not legal advice: a client's counsel approves
the text for each market before go-live (docs/PRIVACY_AND_RETENTION.md)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import workspace
from app.crm import service as crm
from app.models import Call, Lead
from app.settings import get_settings
from app.voice.tools import ToolContext

MARKETS: dict[str, dict[str, Any]] = {
    "AE": {
        "name": "United Arab Emirates",
        "currency": "AED",
        "review": "Federal Decree-Law 45/2021 (PDPL), TDRA and DNCR telemarketing rules",
    },
    "US": {
        "name": "United States",
        "currency": "USD",
        "review": "State recording-consent laws (several need every party's consent), TCPA, "
        "and state AI-disclosure laws",
    },
    "GB": {
        "name": "United Kingdom",
        "currency": "GBP",
        "review": "UK GDPR, Data Protection Act 2018, PECR",
    },
    "AU": {
        "name": "Australia",
        "currency": "AUD",
        "review": "Privacy Act 1988, state surveillance-device laws, Do Not Call Register Act",
    },
    "IN": {
        "name": "India",
        "currency": "INR",
        "review": "DPDP Act 2023 and TRAI commercial-communication rules",
    },
}
# Every market discloses the AI and transcription, and asks before recording. A market may be
# made stricter in the workspace settings, never looser.
DEFAULTS = {
    "disclose_ai": True,
    "disclose_transcription": True,
    "recording_enabled": False,
    "recording_needs_spoken_consent": True,
}


def rules() -> dict[str, Any]:
    own = workspace.setting("call_rules", {}) or {}
    out = DEFAULTS | {
        "recording_enabled": bool(own.get("recording_enabled", False)),
        "disclosure": own.get("disclosure") or "",
    }
    return out


def disclosure() -> str:
    """Spoken in the greeting, before anything else is asked."""
    r = rules()
    if r["disclosure"]:
        return r["disclosure"]
    company, agent = workspace.company_name(), workspace.agent_name()
    text = (
        f"Hello, thank you for calling {company}. This is {agent}, an AI assistant. "
        "This call is transcribed so our team can help you."
    )
    if workspace.is_demo():
        text += " This is a demonstration with fictional properties."
    return text


def greeting() -> str:
    ask = " May we also record it?" if rules()["recording_enabled"] else ""
    return disclosure() + ask + " How can I help with your property search?"


def elapsed(call: Call) -> float:
    return (datetime.now(UTC) - call.started_at).total_seconds()


def time_check(call: Call) -> dict[str, Any]:
    """Added to tool results late in a call, so the agent offers a handover before the limit."""
    s = get_settings()
    t = elapsed(call)
    if call.status != "in_progress" or t < s.handover_offer_seconds:
        return {}
    if t >= s.max_call_seconds - 60:
        return {
            "call_time": "Wrap up now: agree the next step, then say goodbye politely or hand "
            "over. Do not cut the caller off mid-sentence."
        }
    return {"call_time": "This has been a long call. Offer a person or a callback when natural."}


async def opening(db: AsyncSession, call: Call) -> dict[str, Any]:
    """The context Dograh merges into the call before the greeting (all plain strings)."""
    lead = await ToolContext(db, call, "system").lead()
    earlier = (
        await db.scalar(
            select(func.count())
            .select_from(Call)
            .where(Call.lead_id == lead.id, Call.id != call.id)
        )
        or 0
    )
    known = lead.identity_verified_at is not None and earlier > 0
    return {
        "company_name": workspace.company_name(),
        "agent_name": workspace.agent_name(),
        "estara_greeting": greeting(),
        "returning_caller": "yes" if known else "no",
        "caller_name": (lead.full_name or "") if known else "",
        "already_known": _summary(lead) if known else "nothing yet",
        "today": f"{datetime.now(UTC):%A %d %B %Y}",
        "transfer_available": "yes" if workspace.transfer_number() else "no",
        "transfer_number": workspace.transfer_number(),
        "recording_question": "yes" if rules()["recording_enabled"] else "no",
    }


def _summary(lead: Lead) -> str:
    p = crm.profile_text(lead)
    parts = [
        f"{k.replace('_', ' ')}: {p[k]}"
        for k in ("locations", "property_types", "bedrooms", "budget", "purpose", "timeline")
        if p.get(k)
    ]
    return "; ".join(parts) or "nothing yet"
