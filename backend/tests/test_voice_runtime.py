"""The internal tools behind the text demo: idempotency, a full sales conversation, caller
isolation and the summary at the end."""

import json
import re

from conftest import tool_message
from sqlalchemy import func, select

from app.models import Call, CallSummary, FollowUp, Lead, Property, SiteVisit, ToolCall

URL = "/_harness/tools"


def result(resp, i: int = 0) -> dict:  # noqa: ANN001
    assert resp.status_code == 200, resp.text
    return json.loads(resp.json()["results"][i]["result"])


async def test_duplicate_tool_call_is_answered_once(client, seeded) -> None:  # noqa: ANN001
    db = seeded
    body = tool_message("dup-call", ("same-id", "update_buyer_profile", {"name": "Asha"}))
    first = result(await client.post(URL, json=body))
    second = result(await client.post(URL, json=body))
    assert first == second
    assert await db.scalar(select(func.count()).select_from(ToolCall)) == 1
    assert await db.scalar(select(func.count()).select_from(Lead)) == 1


async def test_unknown_tool_and_bad_arguments_fail_softly(client, seeded) -> None:  # noqa: ANN001
    r = result(await client.post(URL, json=tool_message("c2", ("t1", "launch_rocket", {}))))
    assert r["status"] == "error"
    r = result(
        await client.post(
            URL,
            json=tool_message("c2", ("t2", "record_insight", {"kind": "nonsense", "detail": "x"})),
        )
    )
    # The registry rejects an argument outside the tool's schema before the handler runs.
    assert r["status"] == "invalid_arguments" and "kind" in r["errors"][0]
    r = result(
        await client.post(
            URL,
            json=tool_message("c2", ("t3", "get_property_details", {"property_id": "NOPE-1"})),
        )
    )
    assert r["status"] == "unavailable" and "confirm" in r["instruction"]


async def test_full_sales_conversation(client, seeded) -> None:  # noqa: ANN001
    db = seeded
    call = "live-call-1"

    async def say(i: int, name: str, args: dict) -> dict:
        return result(
            await client.post(
                URL,
                json=tool_message(call, (f"t{i}", name, args), number="+919830012345"),
            )
        )

    prof = await say(1, "get_buyer_profile", {})
    assert "locations" in prof["still_unknown"]
    up = await say(
        2,
        "update_buyer_profile",
        {
            "name": "Asha Roy",
            "city": "Kolkata",
            "bedrooms": 3,
            "budget": "2 crore",
            "budget_type": "maximum",
            "timeline": "in 3 months",
            "financing": "own_funds",
        },
    )
    assert {"name", "city", "budget", "timeline"} <= set(up["saved"])
    rec = await say(3, "recommend_properties", {})
    assert rec["status"] == "ok" and rec["results"]
    first = rec["results"][0]
    assert "crore rupees" in first["price"] or "lakh rupees" in first["price"]
    det = await say(4, "get_property_details", {"property_id": first["property_id"]})
    assert det["status"] == "ok" and "payment plans" in det["not_in_data"]
    sig = await say(
        5,
        "record_insight",
        {
            "kind": "buying_signal",
            "category": "visit_interest",
            "detail": "wants to see it Saturday",
        },
    )
    assert sig["status"] == "ok"
    slots = await say(
        6, "get_visit_slots", {"property_id": first["property_id"], "preferred_day": "Saturday"}
    )
    assert slots["status"] == "ok" and slots["slots"]
    book = await say(
        7,
        "book_site_visit",
        {"property_id": first["property_id"], "slot_id": slots["slots"][0]["slot_id"]},
    )
    assert book["status"] == "ok" and book["visit"] == "requested"
    again = await say(
        8,
        "book_site_visit",
        {"property_id": first["property_id"], "slot_id": slots["slots"][1]["slot_id"]},
    )
    assert again["status"] == "unavailable"  # one active visit per property
    obj = await say(
        9, "record_insight", {"kind": "objection", "category": "price", "detail": "a bit high"}
    )
    assert "approach" in obj
    q = await say(10, "qualify_buyer", {})
    assert q["temperature"] in ("HOT", "WARM") and q["reasons"]
    cb = await say(11, "request_callback", {"preferred_time": "tomorrow after 6"})
    assert cb["status"] == "ok"
    faq = await say(12, "get_faq_answer", {"question": "What documents do I need to book?"})
    assert faq["status"] == "ok" and "ID" in faq["answer"]
    t = await say(13, "transfer_to_human", {"reason": "wants a manager"})
    assert t["transfer_allowed"] is False  # demo: callback instead
    det2 = await say(14, "change_site_visit", {"action": "details"})
    assert det2["state"] == "requested"

    lead = await db.scalar(select(Lead))
    assert lead.full_name == "Asha Roy" and lead.phone == "+919830012345"
    assert lead.status == "site_visit_scheduled"
    assert await db.scalar(select(func.count()).select_from(SiteVisit)) == 1
    assert await db.scalar(select(func.count()).select_from(FollowUp)) == 2

    r = await client.post(
        "/_harness/finish",
        json={"call_id": call, "duration": 250, "transcript": "Agent: Hi\nCustomer: Hello"},
    )
    assert r.status_code == 200
    c = await db.scalar(select(Call).where(Call.external_call_id == call))
    await db.refresh(c)
    assert c.status == "ended" and c.duration_seconds == 250
    s = await db.get(CallSummary, c.id)
    assert "Asha Roy" in s.summary and "Recommended action" in s.summary
    assert s.structured["qualification"]["temperature"] in ("HOT", "WARM")


async def test_a_caller_only_sees_their_own_record(client, seeded) -> None:  # noqa: ANN001
    await client.post(
        URL,
        json=tool_message(
            "call-a",
            ("a1", "update_buyer_profile", {"name": "Private Person", "phone": "+15550001111"}),
        ),
    )
    other = result(
        await client.post(URL, json=tool_message("call-b", ("b1", "get_buyer_profile", {})))
    )
    assert "Private" not in json.dumps(other)
    assert other["profile"].get("name") is None


async def test_ai_never_books_without_name_and_phone(client, seeded) -> None:  # noqa: ANN001
    rec = result(
        await client.post(
            URL,
            json=tool_message("call-c", ("c1", "search_properties", {"city": "Kolkata"})),
        )
    )
    code = rec["properties"][0]["property_id"]
    slots = result(
        await client.post(
            URL,
            json=tool_message("call-c", ("c2", "get_visit_slots", {"property_id": code})),
        )
    )
    r = result(
        await client.post(
            URL,
            json=tool_message(
                "call-c",
                (
                    "c3",
                    "book_site_visit",
                    {"property_id": code, "slot_id": slots["slots"][0]["slot_id"]},
                ),
            ),
        )
    )
    assert r["status"] == "needs" and set(r["missing"]) == {"name", "phone"}


async def test_loosely_spoken_property_names_are_found(client, seeded) -> None:  # noqa: ANN001
    """From a live call: the model asked for visit slots for "Skylark Gardens unit A906 in
    Newtown" (the spoken name plus extra words) and got nothing back."""
    rec = result(
        await client.post(
            URL,
            json=tool_message(
                "call-n", ("n1", "recommend_properties", {"city": "Kolkata", "bedrooms": 3})
            ),
        )
    )
    first = rec["results"][0]
    p = await seeded.scalar(select(Property).where(Property.property_code == first["property_id"]))
    # "Skylark Gardens unit A 906, 3 BHK apartment" -> "Skylark Gardens unit A906 in New Town"
    loose = re.sub(r"unit (\w) ", r"unit \1", first["name"].split(",")[0]) + f" in {p.locality}"
    slots = result(
        await client.post(
            URL,
            json=tool_message("call-n", ("n2", "get_visit_slots", {"property_id": loose})),
        )
    )
    assert slots["status"] == "ok", (loose, slots)
    assert slots["slots"]
