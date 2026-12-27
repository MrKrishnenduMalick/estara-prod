"""From an offered visit to a confirmed one, no false confirmation, handover with context, the
transfer lifecycle, and the read-only viewer."""

import itertools
import json

from conftest import MANAGER, as_live, login, tool_message
from sqlalchemy import func, select

from app.auth import hash_password
from app.models import FollowUp, Notification, SiteVisit, TeamMember, TransferEvent, VisitOffer

URL = "/_harness/tools"
_seq = itertools.count()
HOME = "EST-IN-KOL-0033"


async def tool(client, call: str, name: str, args: dict, number: str | None = None) -> dict:  # noqa: ANN001
    body = tool_message(call, (f"{call}-{next(_seq)}", name, args), number=number)
    r = await client.post(URL, json=body)
    assert r.status_code == 200, r.text
    return json.loads(r.json()["results"][0]["result"])


async def test_visit_moves_through_its_statuses(client, seeded) -> None:  # noqa: ANN001
    db = seeded
    assert (
        await tool(
            client, "v1", "record_site_visit_interest", {"response": "offered", "property_id": HOME}
        )
    )["visit"] == "offered"
    out = await tool(
        client, "v1", "record_site_visit_interest", {"response": "accepted", "property_id": HOME}
    )
    assert "not booked yet" in out["next"]
    offer = await db.scalar(select(VisitOffer))
    assert offer.response == "accepted"  # talked about: an offer, not a visit
    assert await db.scalar(select(func.count()).select_from(SiteVisit)) == 0
    h = await login(client, MANAGER)

    slots = await tool(client, "v1", "get_visit_slots", {"property_id": HOME})
    booked = await tool(
        client,
        "v1",
        "book_site_visit",
        {
            "property_id": HOME,
            "slot_id": slots["slots"][0]["slot_id"],
            "name": "Asha Roy",
            "phone": "+919830001234",
        },
    )
    assert booked["status"] == "ok" and booked["visit"] == "requested"
    db.expire_all()
    assert await db.scalar(select(func.count()).select_from(SiteVisit)) == 1
    visit = await db.scalar(select(SiteVisit))
    assert visit.status == "requested" and visit.scheduled_at is not None
    assert await db.scalar(select(Notification).where(Notification.kind == "visit_requested"))

    r = await client.patch(f"/api/visits/{visit.id}", headers=h, json={"status": "confirmed"})
    assert r.status_code == 200 and r.json()["status_label"] == "Confirmed"

    # The buyer asks for another time: a request again, until staff confirm it.
    moved = await tool(
        client,
        "v1",
        "change_site_visit",
        {"action": "reschedule", "slot_id": slots["slots"][1]["slot_id"]},
    )
    assert moved["state"] == "reschedule_requested"
    r = await client.patch(f"/api/visits/{visit.id}", headers=h, json={"status": "confirmed"})
    assert r.status_code == 200 and r.json()["when"] == slots["slots"][1]["time"]

    cancelled = await tool(client, "v1", "change_site_visit", {"action": "cancel"})
    assert cancelled["cancelled"] is True


async def test_failed_booking_never_confirms(client, seeded) -> None:  # noqa: ANN001
    out = await tool(
        client,
        "v2",
        "book_site_visit",
        {
            "property_id": HOME,
            "slot_id": "00000000-0000-0000-0000-000000000000",
            "name": "Asha",
            "phone": "+919830001234",
        },
    )
    assert out["status"] == "unavailable" and "visit" not in out
    assert await seeded.scalar(select(func.count()).select_from(SiteVisit)) == 0


async def test_handoff_in_demo_books_a_callback_with_context(client, seeded) -> None:  # noqa: ANN001
    await tool(
        client,
        "t1",
        "update_buyer_profile",
        {"name": "Kabir", "budget": "1.5 crore", "city": "Kolkata"},
    )
    await tool(client, "t1", "get_property_details", {"property_id": HOME})
    await tool(
        client,
        "t1",
        "record_insight",
        {"kind": "objection", "category": "price", "detail": "feels expensive for Salt Lake"},
    )
    out = await tool(
        client,
        "t1",
        "transfer_to_human",
        {"reason": "wants to negotiate the price", "category": "negotiation"},
    )
    assert out["transfer_allowed"] is False and out["callback"] == "requested"
    ev = await seeded.scalar(select(TransferEvent))
    assert ev.status == "callback" and ev.follow_up_id
    assert ev.context["property_code"] == HOME and ev.context["buyer"] == "Kabir"
    assert "expensive" in ev.context["objections"][0]
    assert await seeded.scalar(select(Notification).where(Notification.kind == "handoff"))


async def test_live_transfer_lifecycle(client, seeded, owner) -> None:  # noqa: ANN001
    await as_live(owner, seeded, transfer_number="+97141234567")
    out = await tool(
        client,
        "live-1",
        "transfer_to_human",
        {"reason": "legal question about the sale deed", "category": "legal"},
        number="+919830005555",
    )
    assert out["transfer_allowed"] is True and "Don't say they are connected" in out["instruction"]
    ev = await seeded.scalar(select(TransferEvent))
    assert ev.status == "requested"  # allowed is not the same as connected
    ev.status = "forwarding"
    await seeded.commit()
    await client.post("/_harness/finish", json={"call_id": "live-1", "ended_reason": "transferred"})
    seeded.expire_all()
    assert (await seeded.scalar(select(TransferEvent))).status == "transferred"

    # A transfer that was allowed but never happened: marked failed, callback created.
    await tool(
        client, "live-2", "transfer_to_human", {"reason": "complaint"}, number="+919830006666"
    )
    await client.post("/_harness/finish", json={"call_id": "live-2", "ended_reason": "user_hangup"})
    seeded.expire_all()
    failed = await seeded.scalar(select(TransferEvent).where(TransferEvent.reason == "complaint"))
    assert failed.status == "failed" and failed.follow_up_id
    assert await seeded.get(FollowUp, failed.follow_up_id)


async def test_viewer_is_read_only(client, seeded) -> None:  # noqa: ANN001
    seeded.add(
        TeamMember(
            email="viewer@estara-demo.com",
            full_name="Vera Viewer",
            role="viewer",
            password_hash=hash_password("Viewer-Password-1"),
        )
    )
    await seeded.commit()
    h = await login(client, ("viewer@estara-demo.com", "Viewer-Password-1"))
    for path in (
        "/api/leads",
        "/api/visits",
        "/api/calls",
        "/api/knowledge",
        "/api/integrations",
    ):
        assert (await client.get(path, headers=h)).status_code == 200, path
    for method, path, body in (
        ("POST", "/api/leads", {"full_name": "x"}),
        ("POST", "/api/knowledge", None),
        ("POST", "/api/integrations/dograh/setup", None),
        ("PUT", "/api/settings/faqs", {"value": []}),
    ):
        r = await client.request(method, path, headers=h, json=body)
        assert r.status_code == 403, (path, r.status_code)
    from app.models import Role

    viewer = await seeded.get(Role, "viewer")
    assert viewer is not None and not any(
        p.endswith((".write", ".manage")) for p in viewer.permissions
    )
