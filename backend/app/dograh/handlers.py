"""What each of the eight contract tools does. Inputs are already validated.

Shared rules: facts come only from the database and carry evidence ids; a lead id is accepted
only for the caller on this call; when something is missing or uncertain the answer says so
with a line the agent can speak. Nothing here can confirm a visit."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app import vocab, workspace
from app.crm import service as crm
from app.dograh import contract as C
from app.followups import service as followups
from app.memory import service as memory
from app.models import (
    BuyerRequirement,
    Concern,
    Consent,
    Lead,
    Project,
    Property,
    Setting,
    SiteVisit,
    TeamMember,
    TransferEvent,
)
from app.money import spoken_price
from app.notify import notify
from app.properties import engine, evidence
from app.visits import service as visits
from app.voice import tools as T
from app.voice import tools_extra as X
from app.voice.tools import ToolContext

Result = dict[str, Any]
CONFIRM_LATER = (
    "I don't have a confirmed answer to that, and I'd rather not guess. "
    "I'll have the team confirm it for you."
)


class NotYours(Exception):
    """The request named a lead that does not belong to this call."""


async def _lead(ctx: ToolContext, claimed: str | None) -> Lead:
    lead = await ctx.lead()
    if claimed:
        try:
            other = await memory.resolve(ctx.db, await ctx.db.get(Lead, uuid.UUID(claimed)))
        except ValueError:
            other = None
        if other is None or other.id != lead.id:
            raise NotYours
    return lead


def _error(message: str, **extra: Any) -> Result:
    return {"status": "unavailable", "message": message, **extra}


async def _place(ctx: ToolContext, ref: str) -> tuple[Property | None, Project | None]:
    """A unit or project from an id, a code or a spoken name."""
    ref = ref.removeprefix("project:").strip()
    try:
        project = await ctx.db.get(Project, uuid.UUID(ref))
        if project:
            return None, project
    except ValueError:
        pass
    by_code = await ctx.db.scalar(
        select(Property).where(func.upper(Property.property_code) == ref.upper())
    )
    if by_code:
        return by_code, by_code.project
    project = await ctx.db.scalar(
        select(Project)
        .where(or_(func.lower(Project.name) == ref.lower(), Project.code == ref))
        .limit(1)
    )
    if project:
        return None, project
    p = await T._property(ctx.db, ref, ctx.call.lead_id)
    return p, (p.project if p else None)


# ---------------------------------------------------------------- 1. get_project_info


async def similar_names(db: AsyncSession, heard: str) -> list[str]:
    """Up to three project or unit names that sound like what was heard (pg_trgm)."""
    if not await db.scalar(text("SELECT true FROM pg_extension WHERE extname = 'pg_trgm'")):
        return []
    rows = await db.execute(
        text(
            "SELECT name, max(similarity(name, :q)) AS s FROM ("
            "SELECT name FROM projects UNION ALL SELECT name FROM properties "
            "WHERE availability <> 'sold_out') n WHERE similarity(name, :q) > 0.3 "
            "GROUP BY name ORDER BY s DESC, name LIMIT 3"
        ),
        {"q": heard[:120]},
    )
    return [r.name for r in rows]


def _or(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " or " + names[-1]


async def get_project_info(ctx: ToolContext, a: C.ProjectInfo) -> Result:
    p, project = await _place(ctx, a.project_id)
    near: list[str] = []
    if p is None and project is None and a.project_id:
        near = await similar_names(ctx.db, a.project_id)
    if near:
        return {
            "status": "unclear",
            "did_you_mean": near,
            "say": f"I want to be sure I heard the name right. Did you mean {_or(near)}?",
            "rule": "Ask which one they mean before giving any fact.",
        }
    if p is None and project is None and not a.question:
        return {
            "status": "not_confirmed",
            "message": "No project or unit by that name.",
            "say": CONFIRM_LATER,
        }
    out: Result = {"status": "ok", "evidence": []}
    if p is not None:
        fresh = evidence.is_fresh(p)
        out["unit"] = {
            k: v
            for k, v in {
                **engine.spoken(p),
                "floor": p.floor,
                "parking_spaces": p.parking,
                "furnishing": p.furnishing,
                "amenities": p.amenities[:12],
                "nearby": (p.connectivity + p.landmarks)[:6],
            }.items()
            if v not in (None, [], "")
        }
        out["unit"]["unit_id"] = out["unit"].pop("property_id")
        if not fresh:
            # Never let an old price sound current.
            out["unit"].pop("price", None)
            out["not_confirmed"] = ["price", "availability"]
        out["evidence"].append(evidence.unit(p))
        await crm.link_property(ctx.db, await ctx.lead(), p.id, "viewed")
    if project is not None:
        units = [
            u
            for u in (
                await ctx.db.scalars(
                    select(Property).where(
                        Property.project_id == project.id, Property.availability.in_(engine.LIVE)
                    )
                )
            ).unique()
            if evidence.is_fresh(u)
        ]
        prices = sorted(units, key=lambda u: u.price_amount)
        out["project"] = {
            k: v
            for k, v in {
                "project_id": str(project.id),
                "name": project.name,
                "developer": project.developer.name if project.developer else None,
                "where": ", ".join(x for x in (project.locality, project.city) if x),
                "overview": project.overview,
                "possession": f"{project.possession_date:%B %Y}"
                if project.possession_date
                else None,
                "registration": project.regulatory_id,
                "units_available_now": len(units),
                "prices_from": spoken_price(prices[0].price_amount, prices[0].currency)
                if prices and prices[0].price_period == "total"
                else None,
                "bedrooms_available": sorted({u.bedrooms for u in units if u.bedrooms is not None}),
            }.items()
            if v not in (None, [], "")
        }
        out["evidence"].append(f"project:{project.id}")
        if prices:
            out["evidence"].append(evidence.unit(prices[0]))
    if a.question:
        found = await X.search_verified_knowledge(
            ctx,
            {"question": a.question, **({"property_id": p.property_code} if p else {})},
        )
        if found.get("status") in ("verified", "partial"):
            passages = found.get("passages") or []
            out["answers"] = [
                {
                    "text": x["text"],
                    "source": x["document"],
                    "evidence_id": evidence.document(x, i),
                    **(
                        {"check_first": x["freshness_warnings"]}
                        if x.get("freshness_warnings")
                        else {}
                    ),
                }
                for i, x in enumerate(passages[:3])
            ]
            out["evidence"] += [x["evidence_id"] for x in out["answers"]]
        else:
            faq = await _faq(ctx, a.question)
            if faq:
                out["answers"] = [
                    {"text": faq, "source": "Approved answers", "evidence_id": "faq:approved"}
                ]
                out["evidence"].append("faq:approved")
            elif found.get("authoritative_property_facts") and p is not None:
                out["note"] = "Answer this from the unit facts above."
            else:
                out["status"] = "not_confirmed"
                out["say"] = CONFIRM_LATER
                out["team_told"] = True
    return out


async def _faq(ctx: ToolContext, question: str) -> str | None:
    if await ctx.db.get(Setting, "faqs") is None:
        return None
    r = await T.get_faq_answer(ctx, {"question": question})
    return r.get("answer")


# ---------------------------------------------------------------- 2. search_units


def _profile_args(a: C.Requirements, skip: set[str] | None = None) -> dict[str, Any]:
    skip = skip or set()
    values = {
        "city": a.city,
        "locality": a.locality,
        "property_type": (a.property_type or "").lower().replace(" ", "_").replace("-", "_"),
        "bedrooms": a.bedrooms,
        "budget": a.budget,
        "budget_type": (a.budget_type or "").lower(),
        "listing_type": (a.listing_type or "").lower(),
        "area_min": a.min_area,
        "amenities": a.amenities,
    }
    return {k: v for k, v in values.items() if v not in (None, "", []) and k not in skip}


async def _hard_needs(
    ctx: ToolContext, lead: Lead, a: C.Requirements, skip: set[str]
) -> dict[str, str]:
    """Requirements kept in buyer memory as must-haves. Returns what could not be read."""
    unclear: dict[str, str] = {}

    async def keep(key: str, value: Any, *, priority: str = "mandatory") -> None:
        await memory.save(
            ctx.db, lead, key, value, priority=priority, call_id=ctx.call.id, actor=ctx.actor
        )

    if a.possession_by and "possession_by" not in skip:
        if "ready" in a.possession_by.lower():
            await keep("ready_to_move", True)
        elif memory.date_of(a.possession_by):
            await keep("possession_by", a.possession_by)
        else:
            unclear["possession_by"] = "Ask for the month and year they need it by."
    if a.parking is not None and "parking" not in skip:
        if a.parking:
            await keep("parking", True)
        else:
            await memory.withdraw(ctx.db, lead, "parking")
    if a.min_area and "min_area" not in skip:
        await keep("min_area", f"{a.min_area:g} sq ft")
    if a.workplace and "workplace" not in skip:
        if a.correction:
            # A correction replaces the old destination; an ordinary addition may keep both.
            await memory.withdraw(ctx.db, lead, "workplace")
        await keep("workplace", a.workplace, priority="strong")
    if a.amenities and "amenities" not in skip:
        if a.correction:
            await memory.withdraw(ctx.db, lead, "amenity")
        for x in a.amenities:
            await keep("amenity", x)
    return unclear


async def search_units(ctx: ToolContext, a: C.SearchUnits) -> Result:
    lead = await ctx.lead()
    before = T._snapshot(lead)
    T._merge_search_args(lead, _profile_args(a), correction=a.correction is True)
    prefs = crm.prefs(lead)
    unclear = await _hard_needs(ctx, lead, a, set())
    if a.budget and "budget" not in unclear:
        from app.parsing import parse_amount

        amount, _cur = parse_amount(a.budget, prefs.budget_currency or T._guess_currency(prefs))
        if not amount:
            unclear["budget"] = "Repeat the budget back and ask whether it is right."
    changes = await T._remember_changes(ctx, lead, before)
    await ctx.db.flush()
    if not (prefs.cities or prefs.localities or prefs.countries):
        return {
            "status": "needs",
            "missing": ["city or area"],
            "message": "Ask which city or area they want before searching.",
            "lead_id": str(lead.id),
        }
    b = await crm.buyer_for(ctx.db, lead)
    # Every stated requirement is hard: nothing is widened, so an empty answer is honest.
    b.mandatory |= {"location", "bedrooms", "property_type", "budget"}
    b.must_have = [
        str(r.value)
        for r in await memory.active(ctx.db, lead.id)
        if r.key == "amenity" and r.priority == "mandatory"
    ]
    b.amenities = [x for x in b.amenities if x not in b.must_have]
    if b.budget and not b.budget_type:
        b.budget_type = "preferred"
    found = await engine.recommend(ctx.db, b, exclude=await crm.rejected_ids(ctx.db, lead))
    base: Result = {
        "lead_id": str(lead.id),
        "searched_for": crm.profile_text(lead),
        "searched_at": datetime.now(UTC).isoformat(timespec="seconds"),
        **({"unclear": unclear} if unclear else {}),
        **({"changed_from_before": changes} if changes else {}),
    }
    state = dict(ctx.call.state or {})
    person = {"name", "status", "temperature", "has_phone"}
    needs = {k: v for k, v in base["searched_for"].items() if k not in person}
    log = {"at": base["searched_at"], "for": needs}
    if not found["results"]:
        nearest = [
            {"name": x["name"], "does_not_meet": x["failed"][:3]} for x in found["excluded"][:3]
        ]
        state["match_log"] = [
            *state.get("match_log", []),
            log | {"matched": [], "rejected": nearest},
        ][-20:]
        ctx.call.state = state
        return base | {
            "status": "no_match",
            "units": [],
            "closest_that_fail": nearest,
            "evidence": [],
            "say": "I don't have anything available right now that meets all of that. "
            "Is there one thing you could be flexible on, or shall I have the team look?",
            "rule": "Do not offer a unit from closest_that_fail as a match.",
        }
    units, ids = [], []
    for r in found["results"]:
        p = await ctx.db.get(Property, uuid.UUID(r["id"]))
        ids.append(evidence.unit(p))
        units.append(
            {
                "unit_id": p.property_code,
                "project_id": str(p.project_id) if p.project_id else None,
                "name": r["name"],
                "where": r["where"],
                "type": r["type"],
                "bedrooms": r.get("bedrooms"),
                "price": r["price"],
                "size": r.get("size"),
                "status": r["status"],
                "availability": r.get("availability"),
                "reasons": r["why_it_fits"],
                "worth_mentioning": r["trade_offs"][:2],
                "evidence_id": ids[-1],
            }
        )
        await crm.link_property(
            ctx.db, lead, p.id, "recommended", f"{r['label']}: {'; '.join(r['why_it_fits'][:3])}"
        )
    state["match_log"] = [
        *state.get("match_log", []),
        log
        | {
            "matched": [
                {"unit_id": u["unit_id"], "reasons": u["reasons"], "evidence_id": u["evidence_id"]}
                for u in units
            ],
            "rejected": [
                {"name": x["name"], "does_not_meet": x["failed"][:3]} for x in found["excluded"][:3]
            ],
        },
    ][-20:]
    state["shortlist"] = [{"code": u["unit_id"], "name": u["name"]} for u in units]
    ctx.call.state = state
    if prefs.budget_amount and (prefs.property_types or prefs.bedrooms_min is not None):
        await crm.advance(ctx.db, lead, "qualified", actor=ctx.actor)
    await crm.advance(ctx.db, lead, "property_recommended", actor=ctx.actor)
    await crm.rescore(ctx.db, lead)
    synthetic = workspace.is_demo()
    return base | {
        "status": "ok",
        "units": units,
        "evidence": ids,
        **({"demo_data": "These are fictional demonstration units."} if synthetic else {}),
    }


# ---------------------------------------------------------------- 3. get_visit_slots


async def get_visit_slots(ctx: ToolContext, a: C.VisitSlots) -> Result:
    p, project = await _place(ctx, a.project_id)
    if project is None:
        return _error(
            "I couldn't find that project.", say="Let me have the team arrange a time with you."
        )
    if p is not None and p.availability not in engine.LIVE:
        return _error("That unit is not available now.", say="That one isn't available now.")
    slots = await visits.open_slots(ctx.db, project, day_hint=a.window)
    if not slots:
        return {
            "status": "none",
            "slots": [],
            "say": "I don't have an open time to offer, so the team will call you to arrange one.",
            "next": "Use create_callback_task.",
        }
    fits = bool(a.window) and all(
        visits.matches_hint(s.starts_at, a.window, project.city) for s in slots
    )
    return {
        "status": "ok",
        "project": project.name,
        "slots": [
            {
                "slot_id": str(s.id),
                "time": visits.label(s.starts_at, project.city),
                "evidence_id": f"slot:{s.id}",
            }
            for s in slots[:4]
        ],
        **({"fits_what_they_asked": fits} if a.window else {}),
        "note": "Local time at the property. The team confirms every visit.",
        "evidence": [f"slot:{s.id}" for s in slots[:4]],
    }


# ---------------------------------------------------------------- 4. create_or_update_lead

_MEMORY_ONLY = {
    "down_payment": "down_payment",
    "floor_preference": "floor",
    "previous_searches": "previous_searches",
    "competitor_projects": "competitor",
    "other_needs": "other",
    "workplace": "workplace",
}
_GUESS_KEYS = {  # tool field -> memory key, for things the model inferred
    "city": "location",
    "locality": "location",
    "property_type": "property_type",
    "bedrooms": "bedrooms",
    "budget": "budget",
    "purpose": "purpose",
    "timeline": "timeline",
    "financing": "financing",
    "possession_by": "possession_by",
    "min_area": "min_area",
    "parking": "parking",
    "family_size": "family",
    **_MEMORY_ONLY,
}


async def create_or_update_lead(ctx: ToolContext, a: C.LeadInput) -> Result:
    lead = await ctx.lead()
    guessed = {str(x) for x in (a.inferred or [])}
    # A guess never enters the profile: it is stored apart, marked, until the caller says it.
    for f in guessed & _GUESS_KEYS.keys():
        value = getattr(a, f)
        key = _GUESS_KEYS[f]
        stated = await ctx.db.scalar(
            select(BuyerRequirement.id)
            .where(
                BuyerRequirement.lead_id == lead.id,
                BuyerRequirement.key == key,
                BuyerRequirement.status == "active",
                BuyerRequirement.source == "explicit",
            )
            .limit(1)
        )
        if value not in (None, "", []) and not stated:
            await memory.save(
                ctx.db,
                lead,
                key,
                value,
                source="inferred",
                priority="exploratory",
                call_id=ctx.call.id,
                actor=ctx.actor,
            )
    args = _profile_args(a, skip=guessed | {"amenities"} & guessed)
    if args.get("city") or args.get("locality"):
        T._merge_search_args(
            lead,
            {k: args[k] for k in ("city", "locality") if k in args},
            correction=a.correction is True,
        )
    for f in ("name", "phone", "email", "timeline", "decision_makers", "family_size"):
        v = getattr(a, f)
        if v not in (None, "") and f not in guessed:
            args[f] = v
    for f, allowed in (("purpose", vocab.PURPOSES), ("financing", vocab.FINANCING)):
        v = (getattr(a, f) or "").lower().replace(" ", "_")
        if v in allowed and f not in guessed:
            args[f] = v
    if a.visit_interest is not None and "visit_interest" not in guessed:
        args["site_visit_interest"] = a.visit_interest
    if a.decision_makers and "decision_makers" not in guessed:
        args["decision_makers_involved"] = True
    out = await T.update_buyer_profile(ctx, args)
    lead = await ctx.lead()  # a returning buyer may have been recognised
    unclear = await _hard_needs(ctx, lead, a, guessed)
    for f, key in _MEMORY_ONLY.items():
        v = getattr(a, f)
        if v and f not in guessed:
            await memory.save(ctx.db, lead, key, v, call_id=ctx.call.id, actor=ctx.actor)
    for place in a.alternative_locations or []:
        if "alternative_locations" not in guessed:
            await memory.save(
                ctx.db,
                lead,
                "alternative_location",
                place,
                priority="flexible",
                call_id=ctx.call.id,
                actor=ctx.actor,
            )
    if a.down_payment and "down_payment" not in guessed:
        _down_payment(lead, a.down_payment)
    if a.recording_consent is not None:
        await recording_answer(ctx, lead, a.recording_consent)
    await crm.assign(ctx.db, lead)
    await ctx.db.flush()
    profile = out["profile"]
    return {
        "status": "ok",
        "lead_id": str(lead.id),
        "saved": out["saved"],
        **({"unclear": unclear} if unclear else {}),
        **({"note": out["identity_check"]} if out.get("identity_check") else {}),
        "known": profile,
        "still_unknown": still_unknown(lead),
        **({"guesses_to_confirm": sorted(guessed)} if guessed else {}),
    }


def _down_payment(lead: Lead, said: str) -> None:
    from app.parsing import parse_amount

    p = crm.prefs(lead)
    if "%" in said or "percent" in said.lower():
        n = memory.parse_int(said)
        p.down_payment_pct = n if n is not None and 0 < n <= 100 else None
        return
    amount, _ = parse_amount(said, p.budget_currency)
    if amount:
        p.down_payment_amount = amount


def still_unknown(lead: Lead) -> list[str]:
    """Gaps worth filling, most useful first. The agent chooses whether and when to ask."""
    p = crm.prefs(lead)
    gaps = [
        ("where they want to live", not (p.cities or p.localities)),
        ("budget", p.budget_amount is None),
        ("how many bedrooms or what type", p.bedrooms_min is None and not p.property_types),
        ("whether it is to live in or to invest", p.purpose is None),
        ("when they need it", p.timeline_months is None and not p.timeline_text),
        ("how they will pay", p.financing is None),
        ("who else is deciding", not p.decision_makers),
        ("their name", not lead.full_name),
        ("a number to reach them", not lead.phone),
    ]
    return [label for label, missing in gaps if missing]


async def recording_answer(ctx: ToolContext, lead: Lead, agreed: bool) -> None:
    ctx.call.recording_consent = "granted" if agreed else "denied"
    ctx.db.add(
        Consent(
            lead_id=lead.id,
            contact_id=lead.contact_id,
            call_id=ctx.call.id,
            kind="recording",
            status="granted" if agreed else "denied",
            market=workspace.profile().market,
            method="spoken",
            evidence="Answer given on the call when asked for permission to record",
            recorded_by="voice agent",
        )
    )


# ---------------------------------------------------------------- 5. request_site_visit


async def request_site_visit(ctx: ToolContext, a: C.VisitRequest) -> Result:
    lead = await _lead(ctx, a.lead_id)
    p, _project = await _place(ctx, a.unit_id)
    if p is None:
        return _error(
            "Which unit is the visit for? Use a unit_id from search_units.",
            say="Which of those would you like to see?",
        )
    if p.availability not in engine.LIVE:
        return _error("That unit is not available now.", say="That one isn't available any more.")
    out = await T.book_site_visit(
        ctx,
        {"property_id": p.property_code, "slot_id": a.slot_id, "name": a.name, "phone": a.phone},
    )
    if out["status"] == "needs":
        return {
            "status": "needs",
            "missing": out["missing"],
            "message": f"Ask for their {' and '.join(out['missing'])} first, then try again.",
        }
    if out["status"] != "ok":
        return _error(
            out["message"],
            say="That time isn't open any more. Let me offer you another.",
            next="Call get_visit_slots again.",
        )
    lead = await ctx.lead()
    visit = await ctx.db.scalar(
        select(SiteVisit)
        .where(SiteVisit.lead_id == lead.id, SiteVisit.property_id == p.id)
        .order_by(SiteVisit.created_at.desc())
        .limit(1)
    )
    if a.rep_id:
        try:
            rep = await ctx.db.get(TeamMember, uuid.UUID(a.rep_id))
        except ValueError:
            rep = None
        if rep and rep.active:
            visit.assigned_to = rep.id
    return {
        "status": "requested",
        "visit_id": str(visit.id),
        "confirmed": False,
        "unit": p.name,
        "time": out["time"],
        "evidence": [f"visit:{visit.id}", evidence.unit(p)],
        "say": f"I've asked for {out['time']}. The sales team will confirm it with you."
        + (" This is a demonstration booking." if visit.demo_booking else ""),
    }


# ---------------------------------------------------------------- 6. log_concern

GUIDANCE = {
    "price": "Ask what figure would feel right, then search again with it. Talk about value "
    "only with facts from your records.",
    "location": "Ask what matters most: the commute, schools or family. Offer another area only "
    "from a new search.",
    "size": "Ask the smallest size that works and search again.",
    "amenities": "Ask which one matters most and search again with it.",
    "family": "Respect it. Offer to send the details they can share, or a visit together.",
    "not_ready": "No pressure. Offer to follow up on a date they choose.",
    "exploring": "Keep it light and offer to follow up later.",
    "trust": "Share only registered facts about the developer and project. Suggest seeing it.",
    "information": "Answer with get_project_info. If it isn't confirmed, the team will confirm.",
    "payment_plan": "Payment terms come from approved documents or the team. Never improvise.",
    "comparison": "Be fair about the other option. Say what this one offers, from the records.",
    "visit": "Offer a call or the details instead.",
    "investment_returns": "Never promise a return. Offer a call with the team.",
    "other": "Acknowledge it, make sure you understood, and answer with facts.",
}
HUMAN_CATEGORIES = {"trust", "payment_plan"}


async def log_concern(ctx: ToolContext, a: C.ConcernInput) -> Result:
    lead = await ctx.lead()
    category = (a.category or "other").lower().replace(" ", "_")
    category = category if category in vocab.OBJECTION_CATEGORIES else "other"
    p = await T._property(ctx.db, a.unit_id, ctx.call.lead_id) if a.unit_id else None
    await T.record_insight(
        ctx,
        {
            "kind": "objection",
            "category": category,
            "detail": a.text,
            "property_id": p.property_code if p else None,
        },
    )
    from app.rag import retrieval

    found = await retrieval.answer(ctx.db, a.text, prop=p, call_id=ctx.call.external_call_id)
    points = (
        [
            {"text": x["text"][:400], "evidence_id": evidence.document(x, i)}
            for i, x in enumerate((found.get("passages") or [])[:2])
        ]
        if found["status"] == "verified"
        else []
    )
    human = bool(a.needs_person) or (category in HUMAN_CATEGORIES and not points)
    row = Concern(
        lead_id=lead.id,
        call_id=ctx.call.id,
        text=a.text,
        exact_words=a.exact_words,
        context=f"About {p.name}" if p else None,
        category=category,
        status="resolved" if a.resolved else ("answered" if points else "open"),
        evidence=points,
        needs_human=human and not a.resolved,
        recommended_response=GUIDANCE[category],
        source="tool",
    )
    ctx.db.add(row)
    await ctx.db.flush()
    return {
        "status": "ok",
        "concern_id": str(row.id),
        "approach": GUIDANCE[category],
        "verified_points": points,
        "evidence": [x["evidence_id"] for x in points],
        "offer_a_person": human,
        **({} if points else {"rule": "No verified point covers this. Don't make one up."}),
    }


# ---------------------------------------------------------------- 7. create_callback_task


async def create_callback_task(ctx: ToolContext, a: C.CallbackTask) -> Result:
    lead = await _lead(ctx, a.lead_id)
    if a.phone:
        lead, _ = await memory.assign_phone(ctx.db, lead, a.phone, lead.full_name, call=ctx.call)
    if a.want_transfer:
        out = await T.transfer_to_human(ctx, {"reason": a.reason, "category": "asked_for_person"})
        if out["transfer_allowed"]:
            return {
                "status": "transfer",
                "transfer_allowed": True,
                "say": "Of course. I'm connecting you to the sales team now.",
                "next": "Use transfer_to_sales. If it fails, say someone will call them back.",
            }
        event = await ctx.db.scalar(
            select(TransferEvent)
            .where(TransferEvent.call_id == ctx.call.id)
            .order_by(TransferEvent.created_at.desc())
            .limit(1)
        )
        task_id = str(event.follow_up_id) if event and event.follow_up_id else None
    else:
        when = followups.parse_when(a.when, workspace.profile()) if a.when else None
        await crm.assign(ctx.db, lead)
        task = await crm.add_follow_up(
            ctx.db,
            lead,
            "callback",
            note=a.reason,
            preferred_time=a.when,
            due_at=when or datetime.now(UTC) + timedelta(hours=2),
            created_by=ctx.actor,
        )
        await ctx.db.flush()
        task_id = str(task.id)
        lead.next_action = f"Call back: {a.when or 'as soon as possible'}"
        await notify(
            ctx.db,
            "handoff",
            f"Callback needed: {lead.full_name or 'a caller'}",
            f"{a.reason}. When: {a.when or 'as soon as possible'}.",
            lead=lead,
        )
        await crm.advance(ctx.db, lead, "follow_up", actor=ctx.actor)
    return {
        "status": "ok",
        "transfer_allowed": False,
        "task_id": task_id,
        **({} if lead.phone else {"missing": ["a number to call"]}),
        "say": "I've asked the sales team to call you"
        + (f" {a.when}" if a.when else " as soon as they can")
        + "."
        + ("" if lead.phone else " What's the best number for you?"),
        "rule": "Don't promise an exact minute.",
    }


# ---------------------------------------------------------------- 8. schedule_followup


async def schedule_followup(ctx: ToolContext, a: C.FollowUp) -> Result:
    lead = await _lead(ctx, a.lead_id)
    when = followups.parse_when(a.date, workspace.profile())
    if when is None:
        return {
            "status": "needs",
            "missing": ["date"],
            "message": "Ask for a day, for example 'next Tuesday' or 'in two weeks'.",
        }
    await crm.assign(ctx.db, lead)
    task = await crm.add_follow_up(
        ctx.db,
        lead,
        "follow_up",
        note=f'Asked to decide later: "{a.exact_words}"' if a.exact_words else "Decide later",
        preferred_time=a.date,
        due_at=when,
        created_by=ctx.actor,
    )
    await crm.advance(ctx.db, lead, "follow_up", actor=ctx.actor)
    lead.next_action, lead.next_action_at = "Follow up as agreed", when
    await ctx.db.flush()
    message, why = None, None
    if a.channel != "call":
        message, why = await followups.schedule(
            ctx.db,
            lead,
            channel=a.channel,
            when=when,
            task=task,
            call_id=ctx.call.id,
            agreed=bool(a.agreed),
            evidence=a.exact_words,
        )
    return {
        "status": "ok",
        "task_id": str(task.id),
        "message_id": str(message.id) if message else None,
        "when": f"{when:%A %d %B}",
        **({"no_message_because": why} if why else {}),
        "say": f"I've noted {when:%A %d %B}. "
        + (
            f"We'll send you a short message by {a.channel.replace('whatsapp', 'WhatsApp')}."
            if message
            else "Someone from the team will be in touch."
        ),
    }


HANDLERS: dict[str, Callable[[ToolContext, Any], Awaitable[Result]]] = {
    "get_project_info": get_project_info,
    "search_units": search_units,
    "get_visit_slots": get_visit_slots,
    "create_or_update_lead": create_or_update_lead,
    "request_site_visit": request_site_visit,
    "log_concern": log_concern,
    "create_callback_task": create_callback_task,
    "schedule_followup": schedule_followup,
}
assert HANDLERS.keys() == C.TOOLS.keys()  # noqa: S101  the contract and code cannot drift
