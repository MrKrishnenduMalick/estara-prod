"""The Dograh contract end to end: authentication, the eight tools, one full inbound call from
ring to dashboard, repeats and races, what happens when things fail, and provisioning."""

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from conftest import ADMIN, MANAGER, OTHER_WS, WS, as_live, login, make_workspace
from fakes import BASE, FakeDograh, FakeLlm, wav
from sqlalchemy import func, select, text, update

from app import db as D
from app import tokens
from app.dograh import completion, contract, handlers, provision
from app.dograh import gateway as door
from app.llm import gateway as llm_gateway
from app.models import (
    BuyerRequirement,
    Call,
    CallIntelligence,
    CallRecording,
    Concern,
    Consent,
    Contact,
    FollowUp,
    Lead,
    LeadProperty,
    OutboundMessage,
    Property,
    RecommendedAction,
    SiteVisit,
    ToolCall,
    TransferEvent,
    WebhookInbox,
)
from app.providers import registry, store
from app.settings import get_settings
from app.voice.prompt import PROMPT_VERSION

CALLER = "+971501234567"


@pytest.fixture
async def phone(client, seeded):  # noqa: ANN001, ANN201
    """Dograh, as ESTARA sees it: a token and a caller."""
    token = await tokens.issue(seeded, "dograh", "test")
    await seeded.commit()
    return Phone(client, {"Authorization": f"Bearer {token}"})


class Phone:
    def __init__(self, client, headers) -> None:  # noqa: ANN001
        self.client, self.headers = client, headers

    async def ring(self, run: str = "501", caller: str = CALLER) -> dict:
        r = await self.client.post(
            "/api/dograh/pre-call",
            headers=self.headers,
            json={
                "event": "call_inbound",
                "call_inbound": {
                    "agent_id": 100,
                    "workflow_run_id": int(run),
                    "from_number": caller,
                    "to_number": "+97144445555",
                },
            },
        )
        assert r.status_code == 200, r.text
        return r.json()["call_inbound"]["initial_context"]

    async def raw(self, tool: str, run: str = "501", caller: str = CALLER, /, **args):  # noqa: ANN003, ANN201
        return await self.client.post(
            f"/api/dograh/tools/{tool}",
            headers=self.headers,
            json={"call_id": run, "caller_number": caller, **args},
        )

    async def use(self, tool: str, run: str = "501", /, **args) -> dict:  # noqa: ANN003
        r = await self.raw(tool, run, **args)
        assert r.status_code == 200, (r.status_code, r.text)
        return r.json()

    async def hang_up(self, run: str = "501", **extra):  # noqa: ANN003, ANN201
        body = {
            "event": "call_completed",
            "call_id": int(run),
            "workflow_id": 100,
            "call_time": datetime.now(UTC).isoformat(),
            "duration": 240,
            "call_status": "user_hangup",
            "caller_number": CALLER,
            **extra,
        }
        return await self.client.post("/api/dograh/call-completed", headers=self.headers, json=body)


@pytest.fixture
async def dograh(seeded, monkeypatch):  # noqa: ANN001, ANN201
    """A connected (stand-in) Dograh."""
    fake = FakeDograh()
    monkeypatch.setattr(registry, "transport", fake.transport)
    real = completion.client

    async def client(db):  # noqa: ANN001, ANN202
        api = await real(db)
        if api:
            api.transport = fake.transport
        return api

    monkeypatch.setattr(completion, "client", client)
    await store.save(seeded, "dograh", {"base_url": BASE}, {"api_key": fake.key}, "test")
    await seeded.commit()
    return fake


SEARCH = {
    "city": "Kolkata",
    "bedrooms": 3,
    "budget": "2 crore",
    "budget_type": "maximum",
    "property_type": "apartment",
}


# ---------------------------------------------------------------- who may call


async def test_only_a_valid_token_gets_in(client, seeded, phone) -> None:  # noqa: ANN001
    body = {"call_id": "1", "city": "Kolkata"}
    url = "/api/dograh/tools/search_units"
    for headers in ({}, {"Authorization": "Bearer nope"}, {"Authorization": "Basic x"}):
        assert (await client.post(url, headers=headers, json=body)).status_code == 401
    voice = await tokens.issue(seeded, "tts", "test")  # right workspace, wrong purpose
    await seeded.commit()
    h = {"Authorization": f"Bearer {voice}"}
    assert (await client.post(url, headers=h, json=body)).status_code == 401
    assert (await phone.raw("search_units", city="Kolkata")).status_code == 200
    await tokens.issue(seeded, "dograh", "test")  # a new token revokes the old one
    await seeded.commit()
    assert (await phone.raw("search_units", city="Kolkata")).status_code == 401


async def test_a_token_only_reaches_its_own_workspace(client, seeded, phone, owner) -> None:  # noqa: ANN001
    await phone.ring()
    await phone.use("create_or_update_lead", name="Asha Roy")
    await make_workspace(owner, OTHER_WS, "other-client", demo=False)
    async with D.sessionmaker()() as s:
        await D.set_workspace(s, OTHER_WS)
        other = await tokens.issue(s, "dograh", "test")
        await s.commit()
    theirs = Phone(client, {"Authorization": f"Bearer {other}"})
    # The same run number and caller, in another client's workspace: a stranger there.
    ctx = await theirs.ring()
    assert ctx["returning_caller"] == "no" and "Asha" not in json.dumps(ctx)
    out = await theirs.use("search_units", **SEARCH)
    assert out["status"] == "no_match" and out["units"] == []
    assert await seeded.scalar(select(func.count()).select_from(Call)) == 1


# ---------------------------------------------------------------- input rules


def test_the_contract_is_the_locked_one() -> None:
    assert list(contract.TOOLS) == [
        "get_project_info",
        "search_units",
        "get_visit_slots",
        "create_or_update_lead",
        "request_site_visit",
        "log_concern",
        "create_callback_task",
        "schedule_followup",
    ]
    for name in contract.TOOLS:
        for p in contract.parameters(name):
            assert p["type"] in {"string", "number", "boolean", "array"} and p["description"]


async def test_strict_inputs(phone) -> None:  # noqa: ANN001
    r = await phone.raw("search_units", bedrooms="lots", planet="Mars")
    assert r.status_code == 422 and r.json()["status"] == "invalid"
    assert {p.split(":")[0] for p in r.json()["problems"]} == {"bedrooms", "planet"}
    assert (await phone.raw("launch_rocket")).status_code == 404
    r = await phone.client.post(
        "/api/dograh/tools/search_units", headers=phone.headers, json={"city": "Kolkata"}
    )
    assert r.status_code == 422 and "call_id" in r.json()["detail"]
    r = await phone.client.post(
        "/api/dograh/tools/search_units", headers=phone.headers, content=b"{oops"
    )
    assert r.status_code == 400
    # Voice models send "" and "null" for things they don't know: that is not an error.
    ok = await phone.use("search_units", city="Kolkata", budget="", locality="null", amenities="")
    assert ok["status"] == "ok"


# ---------------------------------------------------------------- the whole journey

TRANSCRIPT = """[2026-12-27T10:00:01+00:00] assistant: Hello, thank you for calling.
[2026-12-27T10:00:09+00:00] user: Hi, I want a three bedroom apartment in Kolkata.
[2026-12-27T10:00:30+00:00] user: What is the maintenance charge?
[2026-12-27T10:00:35+00:00] assistant: {fact}
[2026-12-27T10:01:10+00:00] user: Honestly the price feels a bit high for us.
[2026-12-27T10:01:20+00:00] assistant: I understand. There is a 12% festive discount today.
[2026-12-27T10:02:00+00:00] user: Can I see it on the weekend?
[2026-12-27T10:02:10+00:00] assistant: I've asked for that time. The team will confirm it.
"""


async def test_one_inbound_call_from_ring_to_dashboard(client, seeded, phone, dograh) -> None:  # noqa: ANN001
    db = seeded
    ctx = await phone.ring()
    # The record exists before the agent speaks, and the greeting discloses the AI.
    lead = await db.scalar(select(Lead))
    assert lead.source == "inbound_call" and lead.phone == CALLER
    assert (await db.get(Contact, lead.contact_id)) is not None
    assert "AI assistant" in ctx["estara_greeting"] and "transcribed" in ctx["estara_greeting"]
    assert ctx["recording_question"] == "no" and "record it" not in ctx["estara_greeting"]
    assert all(isinstance(v, str) for v in ctx.values())

    out = await phone.use(
        "create_or_update_lead",
        name="Asha Roy",
        purpose="family_home",
        timeline="in 3 months",
        financing="loan_approved",
        decision_makers="her husband",
        inferred=["decision_makers"],
    )
    assert out["lead_id"] == str(lead.id) and "budget" in out["still_unknown"]
    assert out["guesses_to_confirm"] == ["decision_makers"]

    found = await phone.use("search_units", **SEARCH)
    assert found["status"] == "ok" and 1 <= len(found["units"]) <= 3
    for u in found["units"]:
        p = await db.scalar(select(Property).where(Property.property_code == u["unit_id"]))
        assert p.bedrooms == 3 and p.price_amount <= 20_000_000 and p.availability != "sold_out"
        assert p.city == "Kolkata" and u["evidence_id"].startswith(f"unit:{u['unit_id']}@")
    unit = found["units"][0]

    info = await phone.use("get_project_info", project_id=unit["unit_id"])
    assert info["unit"]["unit_id"] == unit["unit_id"] and info["evidence"]
    fee = await phone.use(
        "get_project_info",
        project_id=unit["unit_id"],
        question="What is the maintenance charge per square foot?",
    )
    assert fee["status"] == "not_confirmed" and "rather not guess" in fee["say"]

    worry = await phone.use(
        "log_concern",
        text="Price feels high",
        category="price",
        unit_id=unit["unit_id"],
        exact_words="Honestly the price feels a bit high for us.",
    )
    assert worry["concern_id"] and "Never" not in worry.get("say", "")

    slots = await phone.use("get_visit_slots", project_id=unit["unit_id"], window="saturday")
    assert 1 <= len(slots["slots"]) <= 4 and slots["fits_what_they_asked"] is True
    visit = await phone.use(
        "request_site_visit",
        unit_id=unit["unit_id"],
        slot_id=slots["slots"][0]["slot_id"],
        lead_id=out["lead_id"],
    )
    assert visit["status"] == "requested" and visit["confirmed"] is False
    assert "will confirm" in visit["say"]

    fact = f"{unit['name']} is {unit['price']}."
    path = "/api/v1/public/download/workflow/tok/transcript"
    dograh.files[path] = (TRANSCRIPT.format(fact=fact).encode(), "text/plain")
    r = await phone.hang_up(transcript_url=BASE + path, recording_url="")
    assert r.json() == {"ok": True, "duplicate": False}

    db.expire_all()
    call = await db.scalar(select(Call))
    assert call.status == "ended" and call.duration_seconds == 240
    assert call.transcript_status == "available" and call.lead_id == lead.id
    # The invented discount is caught; the true price is not flagged.
    flags = call.state["audit"]["flags"]
    assert len(flags) == 1 and "festive discount" in flags[0]["said"]

    h = await login(client, MANAGER)
    page = (await client.get(f"/api/calls/{call.id}/intelligence", headers=h)).json()
    assert [s["speaker"] for s in page["transcript"]][:2] == ["agent", "customer"]
    assert page["transcript"][1]["at_seconds"] == 8.0 and len(page["transcript"]) == 8
    data = page["intelligence"]
    need = {r["key"]: r for r in data["requirements"]}
    assert need["budget"]["state"] == "stated" and need["purpose"]["state"] == "stated"
    assert need["parking"]["state"] == "unknown"
    assert data["conversation"]["unresolved_questions"] == [
        "What is the maintenance charge per square foot?"
    ]
    asked = [q["text"] for q in data["conversation"]["customer_questions"]]
    assert "Can I see it on the weekend?" in asked
    assert any("team will confirm" in c["text"] for c in data["conversation"]["commitments"])
    assert unit["evidence_id"] in data["conversation"]["evidence"]
    assert data["properties"]["matched"][0]["availability_evidence"]
    assert page["recording"]["status"] == "not_enabled"
    kinds = [a["kind"] for a in page["actions"]]
    assert kinds[0] == "correct_information" and kinds[1] == "confirm_visit"
    assert {"answer_question", "address_objection"} <= set(kinds)
    assert all(a["reason"] for a in page["actions"])

    prof = (await client.get(f"/api/leads/{lead.id}/profile", headers=h)).json()
    assert prof["customer"]["source"] == "Inbound call"
    assert prof["concerns"][0]["exact_words"].startswith("Honestly")
    steps = [j["kind"] for j in prof["journey"]]
    assert steps[0] == "enquiry" and "match" in steps and "visit" in steps

    # Staff confirm. Only now is it a confirmed visit.
    v = await db.scalar(select(SiteVisit))
    assert v.status == "requested" and v.confirmed_by_user_id is None
    r = await client.patch(f"/api/visits/{v.id}", headers=h, json={"status": "confirmed"})
    assert r.status_code == 200 and r.json()["confirmed_by"]


# ---------------------------------------------------------------- honesty


async def test_nothing_matches_is_said_plainly(phone, seeded) -> None:  # noqa: ANN001
    out = await phone.use(
        "search_units", city="Kolkata", bedrooms=3, budget="5 lakh", budget_type="maximum"
    )
    assert out["status"] == "no_match" and out["units"] == [] and out["evidence"] == []
    assert "don't have anything" in out["say"]
    # Requirements are never quietly widened.
    out = await phone.use("search_units", "502", city="Kolkata", locality="Atlantis", bedrooms=3)
    assert out["status"] == "no_match"


async def test_a_misheard_name_is_checked_with_the_caller(phone, seeded) -> None:  # noqa: ANN001
    p = await seeded.scalar(select(Property).order_by(Property.property_code).limit(1))
    heard = p.name.replace("a", "e", 1)[:-1]
    out = await phone.use("get_project_info", project_id=heard)
    assert out["status"] == "unclear" and p.name in out["did_you_mean"], (heard, p.name, out)
    assert "Did you mean" in out["say"] and "unit" not in out
    out = await phone.use("get_project_info", project_id="Zzyzx Qwrtp")
    assert out["status"] == "not_confirmed"


async def test_stale_or_sold_units_are_never_offered(phone, seeded, owner) -> None:  # noqa: ANN001
    db = seeded
    first = (await phone.use("search_units", **SEARCH))["units"]
    await db.execute(
        update(Property)
        .where(Property.property_code == first[0]["unit_id"])
        .values(availability="sold_out")
    )
    await db.commit()
    again = (await phone.use("search_units", "502", **SEARCH))["units"]
    assert first[0]["unit_id"] not in {u["unit_id"] for u in again}
    r = await phone.use("get_visit_slots", project_id=first[0]["unit_id"])
    assert r["status"] == "unavailable"

    # A client's stock that nobody confirmed for 31 days is not "available".
    await as_live(owner, db)
    old = datetime.now(UTC) - timedelta(days=31)
    await db.execute(update(Property).values(data_source="client", verified_at=old))
    await db.commit()
    out = await phone.use("search_units", "503", **SEARCH)
    assert out["status"] == "no_match"
    assert "not been confirmed recently" in json.dumps(out["closest_that_fail"])
    info = await phone.use("get_project_info", "503", project_id=again[0]["unit_id"])
    assert info["not_confirmed"] == ["price", "availability"] and "price" not in info["unit"]
    h = await login(phone.client, MANAGER)
    p = await db.scalar(select(Property).where(Property.property_code == again[0]["unit_id"]))
    r = await phone.client.post("/api/properties/verify", headers=h, json={"ids": [str(p.id)]})
    assert r.json() == {"verified": 1}
    out = await phone.use("search_units", "504", **SEARCH)
    assert [u["unit_id"] for u in out["units"]] == [p.property_code]


async def test_guesses_are_never_stored_as_facts(client, phone, seeded) -> None:  # noqa: ANN001
    await phone.use(
        "create_or_update_lead",
        budget="2 crore",
        purpose="investment",
        city="Kolkata",
        inferred=["purpose", "budget"],
    )
    lead = await seeded.scalar(select(Lead))
    assert lead.preferences.budget_amount is None and lead.preferences.purpose is None
    h = await login(client, MANAGER)
    rows = (await client.get(f"/api/leads/{lead.id}/profile", headers=h)).json()["requirements"]
    need = {r["key"]: r for r in rows}
    assert need["budget"]["state"] == "inferred" and "Confirm it" in need["budget"]["note"]
    assert need["locations"]["state"] == "stated"
    # When the caller then says it, it becomes stated; a second value on the call is a conflict.
    await phone.use("create_or_update_lead", budget="1.5 crore")
    await phone.use("create_or_update_lead", budget="1.8 crore")
    rows = (await client.get(f"/api/leads/{lead.id}/profile", headers=h)).json()["requirements"]
    budget = next(r for r in rows if r["key"] == "budget")
    assert budget["state"] == "conflicting" and "1.5" in budget["note"] and "1.8" in budget["value"]


async def test_another_callers_lead_is_refused(phone, seeded) -> None:  # noqa: ANN001
    mine = await phone.use("create_or_update_lead", name="Asha")
    r = await phone.raw(
        "create_callback_task", "777", "+971509999999", reason="hello", lead_id=mine["lead_id"]
    )
    assert r.status_code == 403 and r.json()["status"] == "refused"
    r = await phone.raw(
        "schedule_followup", "777", "+971509999999", date="tomorrow", lead_id=str(uuid.uuid4())
    )
    assert r.status_code == 403


# ---------------------------------------------------------------- repeats, races, failures


async def test_repeated_writes_happen_once(phone, seeded) -> None:  # noqa: ANN001
    args = {"reason": "Wants to negotiate", "when": "tomorrow evening"}
    first = await phone.use("create_callback_task", **args)
    second = await phone.use("create_callback_task", **args)
    assert second["repeated"] is True and second["task_id"] == first["task_id"]
    many = await asyncio.gather(
        *[phone.raw("log_concern", text="Too far", exact_words="It's too far") for _ in range(6)]
    )
    assert {r.status_code for r in many} == {200}
    assert len({r.json()["concern_id"] for r in many}) == 1
    assert await seeded.scalar(select(func.count()).select_from(Concern)) == 1
    assert await seeded.scalar(select(func.count()).select_from(FollowUp)) == 1
    assert await seeded.scalar(select(func.count()).select_from(Call)) == 1


async def test_two_callers_cannot_take_the_last_place(phone, seeded) -> None:  # noqa: ANN001
    unit = (await phone.use("search_units", **SEARCH))["units"][0]["unit_id"]
    slot = (await phone.use("get_visit_slots", project_id=unit))["slots"][0]["slot_id"]
    results = await asyncio.gather(
        *[
            phone.raw(
                "request_site_visit",
                str(600 + i),
                f"+97150111000{i}",
                unit_id=unit,
                slot_id=slot,
                name=f"Buyer {i}",
            )
            for i in range(5)
        ]
    )
    assert sorted(r.json()["status"] for r in results) == ["requested"] * 2 + ["unavailable"] * 3
    assert (
        await seeded.scalar(
            text("SELECT booked FROM visit_slots WHERE id = CAST(:s AS uuid)"), {"s": slot}
        )
        == 2
    )


async def test_a_failing_tool_answers_safely(phone, seeded, monkeypatch) -> None:  # noqa: ANN001
    async def broken(ctx, a):  # noqa: ANN001, ANN202
        lead = await ctx.lead()
        lead.full_name = "Half done"
        await ctx.db.flush()
        raise RuntimeError("secret connection string")

    monkeypatch.setitem(handlers.HANDLERS, "log_concern", broken)
    r = await phone.raw("log_concern", text="x", exact_words="x")
    assert r.status_code == 500 and "team confirm" in r.json()["say"]
    assert "secret" not in r.text
    seeded.expire_all()
    assert await seeded.scalar(select(Lead).where(Lead.full_name == "Half done")) is None
    row = await seeded.scalar(select(ToolCall))
    assert row.ok is False  # the failure itself is on record


async def test_a_slow_tool_is_cut_off(phone, seeded, monkeypatch) -> None:  # noqa: ANN001
    async def slow(ctx, a):  # noqa: ANN001, ANN202
        await ctx.db.execute(text("SELECT pg_sleep(5)"))

    monkeypatch.setitem(handlers.HANDLERS, "search_units", slow)
    monkeypatch.setenv("TOOL_TIMEOUT_SECONDS", "0.3")
    get_settings.cache_clear()
    try:
        t = asyncio.get_running_loop().time()
        r = await phone.raw("search_units", city="Kolkata")
        assert asyncio.get_running_loop().time() - t < 2
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
    assert r.status_code == 504 and r.json()["rule"] == "Do not guess the answer."
    assert (await phone.use("search_units", city="Kolkata"))["status"] == "ok"


async def test_a_long_call_is_steered_not_cut(phone, seeded) -> None:  # noqa: ANN001
    await phone.ring()
    assert "call_time" not in await phone.use("search_units", city="Kolkata")
    for minutes, words in ((26, "Offer a person"), (29, "Wrap up")):
        await seeded.execute(
            update(Call).values(started_at=datetime.now(UTC) - timedelta(minutes=minutes))
        )
        await seeded.commit()
        assert words in (await phone.use("search_units", city="Kolkata"))["call_time"]


# ---------------------------------------------------------------- a person, later


async def test_transfer_or_callback(phone, seeded, owner) -> None:  # noqa: ANN001
    out = await phone.use("create_callback_task", reason="Wants a person", want_transfer=True)
    assert out["transfer_allowed"] is False and out["task_id"]  # no sales number: a callback
    await as_live(owner, seeded, transfer_number="+97144440000")
    out = await phone.use("create_callback_task", "502", reason="Price talk", want_transfer=True)
    assert out["status"] == "transfer" and out["transfer_allowed"] is True
    ctx = await phone.ring("503")
    assert ctx["transfer_available"] == "yes" and ctx["transfer_number"] == "+97144440000"
    # It was allowed but never happened: nobody is lost.
    await phone.hang_up("502", call_status="user_hangup")
    seeded.expire_all()
    ev = await seeded.scalar(select(TransferEvent).where(TransferEvent.reason == "Price talk"))
    assert ev.status == "failed" and ev.follow_up_id


async def test_deciding_later(phone, seeded) -> None:  # noqa: ANN001
    out = await phone.use("schedule_followup", date="sometime maybe")
    assert out["status"] == "needs"
    out = await phone.use("schedule_followup", date="in two weeks", channel="whatsapp")
    assert out["task_id"] and out["message_id"] is None
    assert "not agreed" in out["no_message_because"]
    out = await phone.use(
        "schedule_followup",
        "502",
        date="in two weeks",
        channel="whatsapp",
        agreed=True,
        exact_words="Yes, WhatsApp is fine",
    )
    assert out["message_id"] is None and "No approved" in out["no_message_because"]
    c = await seeded.scalar(select(Consent).where(Consent.kind == "whatsapp"))
    assert c.status == "granted" and c.evidence == "Yes, WhatsApp is fine"
    await seeded.execute(text("UPDATE message_templates SET approved = true"))
    await seeded.commit()
    out = await phone.use("schedule_followup", "503", date="in two weeks", channel="whatsapp")
    assert out["message_id"]  # the consent is on file for this person
    m = await seeded.scalar(select(OutboundMessage))
    assert m.status == "scheduled" and m.scheduled_at > datetime.now(UTC) + timedelta(days=12)


async def test_a_returning_caller_is_recognised(phone, seeded) -> None:  # noqa: ANN001
    await phone.ring()
    await phone.use("create_or_update_lead", name="Asha Roy", city="Kolkata", budget="2 crore")
    await phone.hang_up()
    ctx = await phone.ring("502")
    assert ctx["returning_caller"] == "yes" and ctx["caller_name"] == "Asha Roy"
    assert "budget" in ctx["already_known"]
    assert await seeded.scalar(select(func.count()).select_from(Lead)) == 1


# ---------------------------------------------------------------- the completion report


async def test_a_repeated_report_is_applied_once(phone, seeded, dograh) -> None:  # noqa: ANN001
    await phone.ring()
    await phone.use("log_concern", text="Too far", exact_words="too far")
    assert (await phone.hang_up()).json()["duplicate"] is False
    for _ in range(3):
        assert (await phone.hang_up(duration=9999)).json() == {"ok": True, "duplicate": True}
    seeded.expire_all()
    inbox = await seeded.scalar(select(WebhookInbox))
    assert inbox.deliveries == 4 and inbox.status == "done"
    assert (await seeded.scalar(select(Call))).duration_seconds == 240
    assert await seeded.scalar(select(func.count()).select_from(CallIntelligence)) == 1
    assert await seeded.scalar(select(func.count()).select_from(Concern)) == 1


async def test_a_failed_report_is_retried_by_the_worker(phone, seeded, dograh) -> None:  # noqa: ANN001
    from app import worker

    await phone.ring()
    path = "/api/v1/public/download/workflow/tok/transcript"
    dograh.fail["/public/download/"] = 503
    await phone.hang_up(transcript_url=BASE + path)
    seeded.expire_all()
    inbox = await seeded.scalar(select(WebhookInbox))
    assert inbox.status == "received" and "503" in inbox.error and inbox.next_try_at
    assert (await seeded.scalar(select(Call))).status == "in_progress"  # nothing half applied
    dograh.fail.clear()
    dograh.files[path] = (b"assistant: Hello\nuser: Hello there\n", "text/plain")
    await seeded.execute(update(WebhookInbox).values(next_try_at=datetime.now(UTC)))
    await seeded.commit()
    out = await worker.one_workspace(WS)
    assert out["reports"] == 1
    seeded.expire_all()
    inbox = await seeded.scalar(select(WebhookInbox))
    assert inbox.status == "done" and "transcript_url" not in inbox.payload
    call = await seeded.scalar(select(Call))
    assert call.transcript_status == "available" and "Customer: Hello there" in call.transcript


async def test_links_to_other_servers_are_not_followed(phone, seeded, dograh) -> None:  # noqa: ANN001
    await phone.ring()
    await phone.hang_up(transcript_url="http://169.254.169.254/latest/meta-data/")
    seeded.expire_all()
    inbox = await seeded.scalar(select(WebhookInbox))
    assert inbox.status == "failed" and "not on the connected Dograh" in inbox.error
    assert not any("meta-data" in p for _, p in dograh.log)


async def test_file_links_written_for_another_address_still_work() -> None:
    """Dograh on a laptop links to localhost or its tunnel; ESTARA knows it by another name."""
    import httpx

    from app.dograh.client import Dograh

    seen = []

    def handle(r: httpx.Request) -> httpx.Response:
        seen.append((r.url.host, r.url.port, r.url.path, r.headers["host"]))
        if r.url.port == 9000:
            return httpx.Response(200, content=b"user: hi", headers={"content-type": "text/plain"})
        return httpx.Response(302, headers={"location": "http://localhost:9000/voice/t.txt?sig=1"})

    api = Dograh("http://host.docker.internal:8000", "k", httpx.MockTransport(handle))
    path = "/api/v1/public/download/workflow/3f2a-tok/transcript"
    for base in ("http://localhost:8000", "https://quick-tunnel.trycloudflare.com"):
        assert (await api.artifact(base + path, 100))[0] == b"user: hi"
    assert {s[0] for s in seen} == {"host.docker.internal"}  # nowhere else was asked
    assert seen[1] == ("host.docker.internal", 9000, "/voice/t.txt", "localhost:9000")
    with pytest.raises(Exception, match="not on the connected"):
        await api.artifact("https://evil.example/api/v1/other", 100)


async def test_missing_links_are_read_from_the_run(phone, seeded, dograh) -> None:  # noqa: ANN001
    path = "/api/v1/public/download/workflow/tok/transcript"
    dograh.files[path] = (b"user: hi\nassistant: hello\n", "text/plain")
    dograh.runs["501"] = {
        "transcript_public_url": BASE + path,
        "recording_public_url": None,
        "cost_info": {"call_duration_seconds": 77},
    }
    await phone.ring()
    await phone.hang_up(duration="", transcript_url="")
    seeded.expire_all()
    call = await seeded.scalar(select(Call))
    assert call.duration_seconds == 77 and call.transcript_status == "available"


async def test_a_missed_call_and_an_abandoned_one(phone, seeded, dograh) -> None:  # noqa: ANN001
    from app import worker

    await phone.ring()
    await phone.hang_up(duration=0)
    seeded.expire_all()
    assert (await seeded.scalar(select(Call))).status == "missed"
    await phone.ring("502", "+971502222222")
    await seeded.execute(
        update(Call)
        .where(Call.external_call_id == "502")
        .values(started_at=datetime.now(UTC) - timedelta(hours=1))
    )
    await seeded.commit()
    assert (await worker.one_workspace(WS))["abandoned"] == 1
    seeded.expire_all()
    c = await seeded.scalar(select(Call).where(Call.external_call_id == "502"))
    assert c.status == "ended" and c.transcript_status == "not_supplied"


# ---------------------------------------------------------------- recording


async def _recorded_call(phone, dograh, run: str, answer: bool | None) -> None:  # noqa: ANN001
    rec = f"/api/v1/public/download/workflow/{run}/recording"
    dograh.files[rec] = (wav(), "audio/wav")
    await phone.ring(run)
    if answer is not None:
        await phone.use("create_or_update_lead", run, recording_consent=answer)
    await phone.hang_up(run, recording_url=BASE + rec)


async def test_recording_needs_the_switch_and_a_yes(client, phone, seeded, owner, dograh) -> None:  # noqa: ANN001
    db = seeded

    async def status(run: str) -> CallRecording:
        db.expire_all()
        c = await db.scalar(select(Call).where(Call.external_call_id == run))
        return await db.scalar(select(CallRecording).where(CallRecording.call_id == c.id))

    await _recorded_call(phone, dograh, "501", True)  # switched off, whatever the caller said
    assert (await status("501")).status == "not_enabled"
    assert not any("/recording" in p for _, p in dograh.log)  # the audio was never fetched

    await as_live(owner, db, call_rules={"recording_enabled": True})
    ctx = await phone.ring("502")
    assert "May we also record it?" in ctx["estara_greeting"]
    await _recorded_call(phone, dograh, "503", None)
    await _recorded_call(phone, dograh, "504", False)
    assert (await status("503")).status == (await status("504")).status == "consent_missing"
    assert not any("/recording" in p for _, p in dograh.log)

    await _recorded_call(phone, dograh, "505", True)
    r = await status("505")
    call_id, stored = r.call_id, r.storage_key
    assert r.status == "available" and r.consent_id and r.content_type == "audio/wav"
    assert timedelta(days=89) < r.expires_at - r.created_at <= timedelta(days=90)

    await phone.ring("506")
    await phone.use("create_or_update_lead", "506", recording_consent=True)
    await phone.hang_up("506")  # no link: nothing is pretended
    assert (await status("506")).status == "not_supplied"

    # Playback goes through the API, by permission, and leaves a trace.
    url = f"/api/calls/{call_id}/recording"
    assert (await client.get(url)).status_code == 401
    from conftest import AGENT

    agent, admin = await login(client, AGENT), await login(client, ADMIN)
    ok = await client.get(url, headers=agent)
    assert ok.status_code == 200 and ok.content == wav()
    assert ok.headers["cache-control"] == "private, no-store"
    assert (await client.get(url + "/download", headers=agent)).status_code == 403
    down = await client.get(url + "/download", headers=admin)
    assert "attachment" in down.headers["content-disposition"]
    listed = (await client.get("/api/recordings", headers=admin)).json()
    assert listed["enabled"] and "storage" not in json.dumps(listed)
    plays = await db.scalar(text("SELECT count(*) FROM audit_log WHERE action LIKE 'recording.%'"))
    assert plays == 2

    # The database itself refuses a longer life or a file without consent.
    from test_security import _state

    assert (
        await _state(
            db,
            "UPDATE call_recordings SET expires_at = created_at + interval '91 days' "
            "WHERE storage_key IS NOT NULL",
        )
        == "23514"
    )
    assert (
        await _state(
            db, "UPDATE call_recordings SET consent_id = NULL WHERE storage_key IS NOT NULL"
        )
        == "23514"
    )

    # Retention deletes the file, not just the row.
    from pathlib import Path

    from app import worker

    f = Path(get_settings().storage_dir) / stored
    assert f.exists() and oct(f.stat().st_mode)[-3:] == "600"
    await db.execute(
        text(
            "UPDATE call_recordings SET expires_at = now() - interval '1 minute' "
            "WHERE storage_key IS NOT NULL"
        )
    )
    await db.commit()
    assert (await worker.one_workspace(WS))["retention"]["recordings"] == 1
    assert not f.exists() and (await status("505")).status == "deleted"
    assert (await client.get(url, headers=agent)).status_code == 404


async def test_a_file_that_is_not_audio_is_refused(phone, seeded, owner, dograh) -> None:  # noqa: ANN001
    await as_live(owner, seeded, call_rules={"recording_enabled": True})
    path = "/api/v1/public/download/workflow/x/recording"
    dograh.files[path] = (b"<script>alert(1)</script>", "audio/wav")
    await phone.ring()
    await phone.use("create_or_update_lead", recording_consent=True)
    await phone.hang_up(recording_url=BASE + path)
    seeded.expire_all()
    r = await seeded.scalar(select(CallRecording))
    assert r.status == "failed" and r.storage_key is None


# ---------------------------------------------------------------- language-model reading


async def test_the_reading_can_only_quote_what_was_said(phone, seeded, dograh, monkeypatch) -> None:  # noqa: ANN001
    from test_llm_gateway import add

    fake = FakeLlm()
    monkeypatch.setattr(llm_gateway, "transport", fake.transport)
    await add(seeded, "groq", "groq-1111")
    fake.plan["groq-1111"] = [
        json.dumps(
            {
                "objections": [
                    {
                        "quote": "the price feels a bit high",
                        "summary": "Price is high",
                        "category": "price",
                        "settled": False,
                    },
                    {
                        "quote": "I hate the lobby",
                        "summary": "invented",
                        "category": "other",
                        "settled": False,
                    },
                ],
                "promises": [{"quote": "Can I see it on the weekend?"}],  # wrong speaker
                "questions": [{"quote": "What is the maintenance charge?", "answered": False}],
                "moments": [{"quote": "Can I see it on the weekend", "why": "Wants to visit"}],
            }
        )
    ]
    path = "/api/v1/public/download/workflow/tok/transcript"
    said = TRANSCRIPT.format(fact="Call me on +971 50 123 4567.")
    dograh.files[path] = (said.encode(), "text/plain")
    await phone.ring()
    await phone.hang_up(transcript_url=BASE + path)
    seeded.expire_all()
    row = await seeded.scalar(select(CallIntelligence))
    assert row.llm_status == "used"
    assert row.data["language_model"]["unverified_items_dropped"] == 2
    concerns = list(await seeded.scalars(select(Concern)))
    assert [c.exact_words for c in concerns] == ["Honestly the price feels a bit high for us."]
    assert concerns[0].source == "transcript"
    assert row.data["conversation"]["moments"][0]["why"] == "Wants to visit"
    q = next(
        x for x in row.data["conversation"]["customer_questions"] if "maintenance" in x["text"]
    )
    assert q["answered"] is False
    sent = json.dumps(fake.calls[0][2])
    assert "123 4567" not in sent and "[number]" in sent  # numbers are not sent out


async def test_without_a_model_the_record_is_still_built(phone, seeded, dograh) -> None:  # noqa: ANN001
    path = "/api/v1/public/download/workflow/tok/transcript"
    dograh.files[path] = (TRANSCRIPT.format(fact="Hello.").encode(), "text/plain")
    await phone.ring()
    await phone.use("search_units", **SEARCH)
    await phone.hang_up(transcript_url=BASE + path)
    seeded.expire_all()
    row = await seeded.scalar(select(CallIntelligence))
    assert row.llm_status == "not_configured" and row.data["properties"]["matched"]
    assert await seeded.scalar(select(func.count()).select_from(RecommendedAction)) >= 2


async def test_workplace_context_is_saved_and_returned_for_matching(client, phone, seeded) -> None:  # noqa: ANN001
    """A buyer workplace is a preference, not an inferred fact or hard constraint."""
    await phone.ring("7001")
    out = await phone.use(
        "create_or_update_lead",
        "7001",
        workplace="Salt Lake Sector V within 5 km",
    )
    assert out["status"] == "ok"
    lead_id = uuid.UUID(out["lead_id"])
    rows = list(
        await seeded.scalars(
            select(BuyerRequirement).where(
                BuyerRequirement.lead_id == lead_id,
                BuyerRequirement.key == "workplace",
                BuyerRequirement.status == "active",
            )
        )
    )
    assert len(rows) == 1
    assert rows[0].value == "Salt Lake Sector V within 5 km"
    assert rows[0].priority == "strong" and rows[0].source == "explicit"
    from app.memory import service as memory

    criteria = memory.criteria(await memory.active(seeded, lead_id))
    assert criteria.workplace == ("Salt Lake Sector V", 5.0, "strong")


async def test_family_size_reaches_property_matching(client, phone, seeded) -> None:  # noqa: ANN001
    await phone.ring("6002")
    out = await phone.use("create_or_update_lead", "6002", family_size=5, purpose="family_home")
    lead = await seeded.get(Lead, uuid.UUID(out["lead_id"]))
    from app.crm import service as crm

    buyer = await crm.buyer_for(seeded, lead)
    assert buyer.family_size == 5
    assert buyer.purpose == "family_home"


async def test_only_explicit_corrections_replace_existing_locations(phone, seeded) -> None:  # noqa: ANN001
    await phone.ring("6003")
    await phone.use("search_units", "6003", city="Kolkata")
    await phone.use("search_units", "6003", city="Delhi")
    lead = await seeded.scalar(select(Lead).where(Lead.phone == CALLER))
    from app.crm import service as crm

    assert set(crm.prefs(lead).cities) == {"Kolkata", "Delhi"}
    await phone.use("search_units", "6003", city="Mumbai", correction=True)
    await seeded.refresh(lead)
    assert crm.prefs(lead).cities == ["Mumbai"]


# ---------------------------------------------------------------- setting Dograh up


async def test_setup_builds_the_agent_and_checks_it(client, seeded, dograh, monkeypatch) -> None:  # noqa: ANN001
    from test_llm_gateway import add

    monkeypatch.setenv("PUBLIC_BASE_URL", "https://estara.example.com")
    get_settings.cache_clear()
    try:
        h = await login(client, ADMIN)
        r = await client.post("/api/integrations/dograh/setup", headers=h, json={})
        assert r.status_code == 409 and "Deepgram" in r.json()["detail"]
        assert await tokens.current(seeded, "dograh") is None  # nothing left half done

        await store.save(seeded, "deepgram", {}, {"api_key": "dg-key-00000001"}, "t")
        await store.save(seeded, "rumik", {"speaker": "aisha"}, {"api_key": "rk-key-0001"}, "t")
        await add(seeded, "groq", "groq-1111")
        await add(seeded, "groq", "groq-2222")
        r = await client.post("/api/integrations/dograh/setup", headers=h, json={})
        assert r.status_code == 200, r.text
        out = r.json()
        assert out["service"]["state"] == "healthy", out["service"]
        assert len(dograh.tools) == 9  # eight and end_call; no transfer without a number

        wid = int(out["workflow_id"])
        w = dograh.workflows[wid]
        start, hook = w["workflow_definition"]["nodes"]
        assert PROMPT_VERSION in start["data"]["prompt"]
        assert "AI assistant" in start["data"]["greeting"]
        assert start["data"]["allow_greeting_interrupt"] is False
        assert hook["data"]["endpoint_url"].endswith("/api/dograh/call-completed")
        assert w["workflow_configurations"]["max_call_duration"] == 1860
        conf = next(iter(dograh.configurations.values()))["configuration"]
        by_id = {c["uuid"]: c for c in dograh.connections.values()}
        assert conf["stt"]["settings"]["model"] == "nova-3-general"
        assert conf["llm"]["settings"]["model"] == "openai/gpt-oss-120b"
        back = conf["llm_fallback"]["rules"][0]["target"]
        assert by_id[back["provider_connection_uuid"]]["provider"] == "groq"
        assert back["settings"]["model"] == "openai/gpt-oss-20b"
        voice = by_id[conf["tts"]["provider_connection_uuid"]]
        assert voice["provider"] == "speaches" and conf["tts"]["settings"]["model"] == "mulberry"
        assert voice["connection_settings"]["base_url"].endswith("/api/voice/tts/v1")

        # The token it installed really works, and running it again updates in place.
        sent = next(iter(dograh.credentials.values()))["credential_data"]["token"]
        p = Phone(client, {"Authorization": f"Bearer {sent}"})
        assert (await p.raw("search_units", city="Kolkata")).status_code == 200
        r = await client.post("/api/integrations/dograh/setup", headers=h, json={})
        assert r.json()["workflow_id"] == str(wid)
        assert (len(dograh.tools), len(dograh.workflows), len(dograh.credentials)) == (9, 1, 1)
        assert (await p.raw("search_units", city="Kolkata")).status_code == 401  # rotated

        # A changed tunnel address is noticed, in words an operator can act on.
        monkeypatch.setenv("PUBLIC_BASE_URL", "https://new-tunnel.example.com")
        get_settings.cache_clear()
        s = (await client.post("/api/integrations/dograh/test", headers=h)).json()
        assert s["state"] == "degraded" and "tunnel address change" in s["detail"]
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


async def test_a_failed_setup_keeps_the_working_token(client, seeded, dograh, monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://estara.example.com")
    get_settings.cache_clear()
    try:
        old = await tokens.issue(seeded, "dograh", "t")
        await seeded.commit()
        dograh.fail["/tools/"] = 500
        h = await login(client, ADMIN)
        r = await client.post(
            "/api/integrations/dograh/setup", headers=h, json={"with_models": False}
        )
        assert r.status_code == 409 and "simulated 500" in r.json()["detail"]
        now = await tokens.current(seeded, "dograh")
        assert now.token_hash == tokens.digest(old)
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


def test_the_manual_bundle_holds_no_secret() -> None:
    b = provision.bundle()
    assert len(b["tools"]) == 10 and "est_dograh" not in json.dumps(b)


async def test_ids_in_the_workflow_are_hidden_from_the_key_function() -> None:
    a, _ = door._key("1", "x", {"b": 1, "a": 2}, None)
    b, _ = door._key("1", "x", {"a": 2, "b": 1}, None)
    assert a == b != door._key("2", "x", {"a": 2, "b": 1}, None)[0]
    assert await asyncio.sleep(0) is None


async def test_links_are_recorded(phone, seeded) -> None:  # noqa: ANN001
    await phone.use("search_units", **SEARCH)
    rel = set(await seeded.scalars(select(LeadProperty.relation)))
    assert rel == {"recommended"}
