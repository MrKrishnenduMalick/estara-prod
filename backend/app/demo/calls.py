"""Fictional phone calls for the demo workspace, played through the real tools and the real
after-call steps, so every record they leave is one the product itself wrote. Their ids start
with "demo-", which keeps them out of the go-live checks."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import workspace
from app.dograh import completion, contract, policy
from app.dograh.gateway import call_for
from app.dograh.handlers import HANDLERS
from app.intel import build
from app.models import Call, Property, ToolCall
from app.voice import runtime
from app.voice.tools import ToolContext

Step = tuple[str, Any]


class _Files:
    """Stands in for Dograh's file links while the demo is being made."""

    def __init__(self, transcript: str) -> None:
        self.transcript = transcript

    async def artifact(self, _url: str, _limit: int) -> tuple[bytes, str]:
        return self.transcript.encode(), "text/plain"


async def _play(db: AsyncSession, ref: str, caller: str, ago: timedelta, steps: list[Step]) -> None:
    began = datetime.now(UTC) - ago
    call, _ = await call_for(db, ref, caller=caller, called="+97140000000", agent_id="0")
    call.started_at = call.disclosure_given_at = began
    lines, at, got = [], began, {}
    opening = await policy.opening(db, call)
    say: list[tuple[str, str]] = [("assistant", opening["estara_greeting"])]
    for who, what in steps:
        if who not in contract.TOOLS:
            say.append((who, what(got) if callable(what) else what))
            continue
        args = contract.TOOLS[who][0].model_validate(what(got) if callable(what) else what)
        got[who] = runtime._jsonable(await HANDLERS[who](ToolContext(db, call), args))
        db.add(
            ToolCall(
                external_call_id=ref,
                tool_call_id=f"{ref}:{len(got)}:{who}",
                tool_name=who,
                arguments=args.model_dump(exclude_none=True, mode="json"),
                result=got[who],
                ok=True,
                duration_ms=0,
                created_at=began + timedelta(seconds=12 + 9 * len(say)),
            )
        )
        await db.flush()
    for who, words in say:
        at += timedelta(seconds=3 + len(words) // 14)
        lines.append(f"[{at.isoformat()}] {who}: {words}")
    await completion.process(
        db,
        {
            "call_id": ref,
            "call_time": began.isoformat(),
            "duration": int((at - began).total_seconds()) + 6,
            "call_status": "user_hangup",
            "caller_number": caller,
            "transcript_url": "demo",
        },
        _Files("\n".join(lines)),  # type: ignore[arg-type]
    )
    call.cost_usd = None
    await db.flush()


def _unit(got: dict[str, Any], i: int = 0) -> dict[str, Any]:
    return got["search_units"]["units"][min(i, len(got["search_units"]["units"]) - 1)]


def _visit_script(city: str, bedrooms: int, budget: str) -> list[Step]:
    return [
        ("user", f"Hi, I'm Nadia Farouk. I'm looking for a {bedrooms} bedroom apartment here."),
        ("assistant", "Lovely to meet you, Nadia. Is this a home for your family?"),
        ("user", f"Yes, for the four of us. We'd like to stay under {budget}, that's our limit."),
        ("user", "We hope to move within three months. The bank has already approved our loan."),
        ("user", "My husband decides with me, so he needs to see it too."),
        (
            "create_or_update_lead",
            {
                "name": "Nadia Farouk",
                "city": city,
                "bedrooms": bedrooms,
                "property_type": "apartment",
                "budget": budget,
                "budget_type": "maximum",
                "purpose": "family_home",
                "timeline": "within three months",
                "financing": "loan_approved",
                "decision_makers": "her husband",
                "family_size": 4,
            },
        ),
        (
            "search_units",
            {
                "city": city,
                "bedrooms": bedrooms,
                "property_type": "apartment",
                "budget": budget,
                "budget_type": "maximum",
            },
        ),
        (
            "assistant",
            lambda g: (
                f"One that fits is {_unit(g)['name']}, at {_unit(g)['price']}. "
                "It is within your limit."
            ),
        ),
        ("user", "What is the service charge per square foot?"),
        (
            "get_project_info",
            lambda g: {
                "project_id": _unit(g)["unit_id"],
                "question": "What is the service charge per square foot?",
            },
        ),
        (
            "assistant",
            "It is billed quarterly, per square foot. I don't have a confirmed rate for this "
            "project, so I'd rather not guess. The team will send it to you.",
        ),
        ("user", "Okay. Honestly the price still feels a bit high for us."),
        (
            "log_concern",
            lambda g: {
                "text": "The price feels high",
                "category": "price",
                "exact_words": "Honestly the price still feels a bit high for us.",
                "unit_id": _unit(g)["unit_id"],
            },
        ),
        ("assistant", "I understand. Would it help to see it before you decide?"),
        ("user", "Yes. Could we come on Saturday?"),
        (
            "get_visit_slots",
            lambda g: {"project_id": _unit(g)["unit_id"], "window": "saturday"},
        ),
        (
            "request_site_visit",
            lambda g: {
                "unit_id": _unit(g)["unit_id"],
                "slot_id": g["get_visit_slots"]["slots"][0]["slot_id"],
            },
        ),
        ("assistant", "I've asked for that time. The sales team will confirm it with you."),
        ("user", "Great, thank you."),
    ]


def _later_script(city: str, bedrooms: int, budget: str) -> list[Step]:
    return [
        ("user", "Hello, I saw your listing. I'm thinking about an apartment as an investment."),
        ("assistant", "Happy to help. What budget do you have in mind?"),
        ("user", f"Around {budget}. Two bedrooms would be fine, maybe three."),
        (
            "create_or_update_lead",
            {
                "name": "Omar Haddad",
                "city": city,
                "bedrooms": bedrooms,
                "budget": budget,
                "budget_type": "flexible",
                "purpose": "investment",
                "financing": "undecided",
                "inferred": ["financing"],
            },
        ),
        ("search_units", {"city": city, "bedrooms": bedrooms, "budget": budget}),
        (
            "assistant",
            lambda g: (
                f"{_unit(g)['name']} is {_unit(g)['price']}, and there is a 15% launch "
                "discount this week."
            ),
        ),
        ("user", "Another developer quoted me less. I need to compare first."),
        (
            "log_concern",
            {
                "text": "Comparing with another developer",
                "exact_words": "Another developer quoted me less. I need to compare first.",
                "category": "comparison",
            },
        ),
        ("user", "Call me in two weeks please."),
        (
            "schedule_followup",
            {"date": "in two weeks", "channel": "call", "exact_words": "Call me in two weeks"},
        ),
        ("assistant", "Of course. Someone from the team will call you in two weeks."),
    ]


async def _choice(db: AsyncSession, bedrooms: int) -> tuple[str, str] | None:
    """A city and a budget for which the demo inventory really has a match."""
    p = await db.scalar(
        select(Property)
        .where(
            Property.property_type == "apartment",
            Property.bedrooms == bedrooms,
            Property.availability == "available",
            Property.listing_type == "sale",
            Property.project_id.is_not(None),
        )
        .order_by(
            (Property.country == policy.MARKETS[workspace.profile().market]["name"]).desc(),
            Property.price_usd,
        )
        .limit(1)
    )
    if p is None:
        return None
    # A little above the price, in the words a caller would use.
    if p.currency == "INR":
        return p.city, f"{math.ceil(p.price_amount / 100_000 * Decimal('1.05'))} lakh rupees"
    return p.city, f"{math.ceil(p.price_amount / 100_000 * Decimal('1.05')) / 10:g} million"


async def play_all(db: AsyncSession) -> int:
    """Two rich calls, then the after-call record for the simpler historical ones."""
    n = 0
    for ref, caller, ago, bedrooms, script in (
        ("demo-call-visit", "+971500000101", timedelta(hours=5), 3, _visit_script),
        ("demo-call-later", "+971500000102", timedelta(days=1), 2, _later_script),
    ):
        if picked := await _choice(db, bedrooms):
            await _play(db, ref, caller, ago, script(picked[0], bedrooms, picked[1]))
            n += 1
    for call in list(await db.scalars(select(Call).where(Call.data_source == "demo"))):
        if not call.external_call_id.startswith("demo-call-") and call.status == "ended":
            await build.for_call(db, call, use_llm=False)
            n += 1
    return n
