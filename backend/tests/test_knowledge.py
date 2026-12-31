"""Knowledge base: upload, verification gate, cited retrieval, fail-closed answers, versions,
dynamic facts from the property tables, and role checks."""

import json

from conftest import ADMIN, AGENT, MANAGER, login, tool_message
from sqlalchemy import select

from app.knowledge import service as kb
from app.models import FollowUp, LeadEvent, Notification

BOOKING = """# Booking process
To book a home with Estara Realty you pay a booking token of 2 percent of the agreement
value. The token is refundable within 15 days of booking if the bank declines the home loan.

# Documents required
Buyers need PAN card, Aadhaar card, two passport photographs and the last three months of
salary slips. NRI buyers also need a passport copy and an overseas address proof.

# Cancellation and refund
After 15 days a cancellation attracts a fee of 1 percent of the agreement value. Refunds are
paid within 45 days of a written cancellation request.
"""


def tiny_pdf(text: str) -> bytes:
    content = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offs)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objs) + 1, xref)
    return out


async def upload(client, h, **form) -> dict:  # noqa: ANN001
    files = form.pop("files", None)
    r = await client.post("/api/knowledge", headers=h, data=form, files=files)
    assert r.status_code == 200, r.text
    return r.json()


async def ask(client, call: str, question: str, **extra) -> dict:  # noqa: ANN001
    body = tool_message(
        call, (f"{call}-{question}", "search_verified_knowledge", {"question": question, **extra})
    )
    r = await client.post("/_harness/tools", json=body)
    return json.loads(r.json()["results"][0]["result"])


async def test_unverified_documents_are_never_evidence(client, seeded) -> None:  # noqa: ANN001
    h = await login(client, MANAGER)
    doc = await upload(client, h, title="Booking guide", doc_type="policy", text=BOOKING)
    assert doc["status"] == "pending" and doc["chunks"] >= 3
    out = await ask(client, "k1", "What documents do NRI buyers need?")
    assert out["status"] == "not_found"  # pending: not authoritative yet

    r = await client.post(
        f"/api/knowledge/{doc['id']}/verify",
        headers=h,
        json={"status": "verified", "note": "checked with legal"},
    )
    assert r.status_code == 200 and r.json()["status"] == "verified"
    out = await ask(client, "k2", "What documents do NRI buyers need?")
    assert out["status"] == "verified", out
    top = out["passages"][0]
    assert "passport" in top["text"].lower() and top["section"] == "Documents required"
    assert top["document"] == "Booking guide" and top["version"] == 1 and top["verified_at"]


async def test_unknown_answers_fail_closed_and_create_a_follow_up(client, seeded) -> None:  # noqa: ANN001
    h = await login(client, MANAGER)
    doc = await upload(client, h, title="Booking guide", doc_type="policy", text=BOOKING)
    await client.post(f"/api/knowledge/{doc['id']}/verify", headers=h, json={"status": "verified"})
    out = await ask(client, "k3", "Is there a swimming pool on the terrace?")
    assert out["status"] == "not_found" and out["follow_up"] == "created"
    assert "don't have a confirmed answer" in out["say"]
    db = seeded
    assert await db.scalar(select(LeadEvent).where(LeadEvent.kind == "unanswered"))
    assert await db.scalar(select(FollowUp).where(FollowUp.note.contains("swimming")))
    assert await db.scalar(select(Notification).where(Notification.kind == "unanswered_question"))


async def test_speech_errors_and_synonyms_still_find_the_passage(client, seeded) -> None:  # noqa: ANN001
    h = await login(client, MANAGER)
    doc = await upload(client, h, title="Booking guide", doc_type="policy", text=BOOKING)
    await client.post(f"/api/knowledge/{doc['id']}/verify", headers=h, json={"status": "verified"})
    out = await ask(client, "k4", "how long does a refund take after I cancel")
    assert out["status"] == "verified"
    assert "45 days" in out["passages"][0]["text"]


async def test_new_version_needs_verification_again(client, seeded) -> None:  # noqa: ANN001
    h = await login(client, MANAGER)
    doc = await upload(client, h, title="Booking guide", doc_type="policy", text=BOOKING)
    await client.post(f"/api/knowledge/{doc['id']}/verify", headers=h, json={"status": "verified"})
    r = await client.put(
        f"/api/knowledge/{doc['id']}/content",
        headers=h,
        data={"text": BOOKING.replace("45 days", "30 days")},
    )
    assert r.json()["version"] == 2 and r.json()["status"] == "pending"
    assert (await ask(client, "k5", "when are refunds paid"))["status"] == "not_found"
    detail = (await client.get(f"/api/knowledge/{doc['id']}", headers=h)).json()
    assert [v["status"] for v in detail["verifications"]][:2] == ["pending", "verified"]
    r = await client.post(f"/api/knowledge/{doc['id']}/reindex", headers=h)
    assert r.status_code == 200 and r.json()["chunks"] == detail["chunks"]


async def test_dynamic_facts_come_from_the_property_table(client, seeded) -> None:  # noqa: ANN001
    h = await login(client, MANAGER)
    stale = "# Pricing\nThe Salt Lake apartment price is 90 lakh with a festive discount."
    doc = await upload(
        client,
        h,
        title="Old price sheet",
        doc_type="brochure",
        text=stale,
        property_code="EST-IN-KOL-0033",
    )
    await client.post(f"/api/knowledge/{doc['id']}/verify", headers=h, json={"status": "verified"})
    out = await ask(
        client, "k6", "what is the price of this apartment", property_id="EST-IN-KOL-0033"
    )
    assert "price" in out["dynamic_topics"]
    facts = out["authoritative_property_facts"]
    assert "1.53" in facts["price"] and "property database" in facts["source"]
    assert "property tools" in out["instruction"]


async def test_pdf_upload_and_roles(client, seeded) -> None:  # noqa: ANN001
    agent = await login(client, AGENT)
    r = await client.post("/api/knowledge", headers=agent, data={"title": "x", "text": "y"})
    assert r.status_code == 403
    assert (await client.get("/api/knowledge", headers=agent)).status_code == 200
    h = await login(client, MANAGER)
    pdf = tiny_pdf("Clubhouse timings are 6 am to 10 pm every day")
    doc = await upload(
        client,
        h,
        title="Clubhouse rules",
        doc_type="policy",
        files={"file": ("rules.pdf", pdf, "application/pdf")},
    )
    assert doc["file_name"] == "rules.pdf" and doc["chunks"] == 1
    r = await client.post(
        f"/api/knowledge/{doc['id']}/verify", headers=agent, json={"status": "verified"}
    )
    assert r.status_code == 403  # agents read, they don't verify
    admin = await login(client, ADMIN)
    await client.post(
        f"/api/knowledge/{doc['id']}/verify", headers=admin, json={"status": "verified"}
    )
    out = await ask(client, "k7", "clubhouse timings")
    assert out["status"] == "verified" and out["passages"][0]["page"] == 1
    await client.post(f"/api/knowledge/{doc['id']}/archive", headers=h)
    assert (await ask(client, "k8", "clubhouse timings"))["status"] == "not_found"


def test_chunker_keeps_sections() -> None:
    pieces = kb.chunk([(None, BOOKING)])
    assert [p.section for p in pieces] == [
        "Booking process",
        "Documents required",
        "Cancellation and refund",
    ]
    long = " ".join(f"w{i}" for i in range(400))
    windows = kb.chunk([(3, long)])
    assert len(windows) == 4 and all(w.page == 3 for w in windows)  # starts 0,110,220,330
    assert windows[1].text.split()[0] == f"w{kb.CHUNK_WORDS - kb.OVERLAP}"


async def test_rag_rephrased_and_multilingual_site_visit_questions(client, seeded) -> None:  # noqa: ANN001
    h = await login(client, MANAGER)
    policy = (
        "# Site visit policy\n"
        "Prospective buyers may visit the property on Sundays. "
        "Sunday site visits start at 10 AM and must be scheduled in advance."
    )
    doc = await upload(client, h, title="Site visit policy", doc_type="policy", text=policy)
    await client.post(f"/api/knowledge/{doc['id']}/verify", headers=h, json={"status": "verified"})

    questions = [
        "Can I come and see the property on Sunday?",
        "Are Sunday property viewings possible?",
        "क्या मैं रविवार को प्रॉपर्टी देखने आ सकता हूँ?",
        "রবিবার কি আমি প্রপার্টি দেখতে আসতে পারি?",
    ]
    for index, question in enumerate(questions):
        out = await ask(client, f"rag-visit-language-{index}", question)
        assert out["status"] in ("verified", "partial"), (question, out)
        assert any(
            p.get("section") == "Site visit policy"
            and "sundays" in p.get("text", "").lower()
            and "10 am" in p.get("text", "").lower()
            for p in out.get("passages", [])
        ), (question, out)


async def test_rag_rephrased_refund_questions_retrieve_same_verified_evidence(
    client, seeded
) -> None:  # noqa: ANN001
    h = await login(client, MANAGER)
    doc = await upload(client, h, title="Booking guide", doc_type="policy", text=BOOKING)
    await client.post(f"/api/knowledge/{doc['id']}/verify", headers=h, json={"status": "verified"})

    questions = [
        "How long does a refund take after cancellation?",
        "When will I receive my money back if I cancel?",
        "What is the refund processing period?",
    ]
    for index, question in enumerate(questions):
        out = await ask(client, f"rag-refund-rephrase-{index}", question)
        assert out["status"] == "verified", (question, out)
        assert any(
            p.get("section") == "Cancellation and refund" and "45 days" in p.get("text", "").lower()
            for p in out.get("passages", [])
        ), (question, out)


async def test_rag_decomposes_multi_part_questions_with_separate_evidence(client, seeded) -> None:  # noqa: ANN001
    h = await login(client, MANAGER)
    doc = await upload(client, h, title="Booking guide", doc_type="policy", text=BOOKING)
    await client.post(f"/api/knowledge/{doc['id']}/verify", headers=h, json={"status": "verified"})

    out = await ask(
        client,
        "rag-multi",
        "What documents do NRI buyers need and how long do refunds take?",
    )
    assert out["status"] == "verified", out
    assert len(out["parts"]) >= 2
    assert all(part["decision"] == "answered" for part in out["parts"])
    assert any("passport" in p["text"].lower() for p in out["passages"])
    assert any("45 days" in p["text"].lower() for p in out["passages"])


async def test_rag_withholds_evidence_past_its_review_date(client, seeded) -> None:  # noqa: ANN001
    from datetime import date, timedelta

    h = await login(client, MANAGER)
    doc = await upload(
        client,
        h,
        title="Expired booking policy",
        doc_type="policy",
        text="# Booking process\\nThe booking token is 2 percent of the agreement value.",
        review_by=(date.today() - timedelta(days=1)).isoformat(),
    )
    await client.post(f"/api/knowledge/{doc['id']}/verify", headers=h, json={"status": "verified"})

    out = await ask(client, "rag-stale-policy", "What is the booking token amount?")
    assert out["status"] == "not_found", out
    assert not out.get("passages", [])
    assert "overdue for review" in out.get("reason", "")


async def test_rag_returns_only_supported_parts_of_a_multipart_question(client, seeded) -> None:  # noqa: ANN001
    h = await login(client, MANAGER)
    doc = await upload(client, h, title="Booking guide", doc_type="policy", text=BOOKING)
    await client.post(f"/api/knowledge/{doc['id']}/verify", headers=h, json={"status": "verified"})

    out = await ask(
        client,
        "rag-partial-evidence",
        "What documents do NRI buyers need and what is the terrace pool policy?",
    )
    assert out["status"] == "partial", out
    assert any(part["decision"] == "answered" for part in out["parts"])
    assert any(part["decision"] == "withheld" for part in out["parts"])
    assert all("passport" in p["text"].lower() for p in out["passages"])


async def test_rag_withholds_conflicting_verified_policy_evidence(client, seeded) -> None:  # noqa: ANN001
    h = await login(client, MANAGER)
    first = await upload(
        client,
        h,
        title="Booking guide",
        doc_type="policy",
        text="# Booking process\nThe booking token is 2 percent of the agreement value.",
    )
    second = await upload(
        client,
        h,
        title="Revised booking guide",
        doc_type="policy",
        text="# Booking process\nThe booking token is 5 percent of the agreement value.",
    )
    for doc in (first, second):
        await client.post(
            f"/api/knowledge/{doc['id']}/verify", headers=h, json={"status": "verified"}
        )

    out = await ask(client, "rag-conflict", "What is the booking token amount?")
    assert out["status"] == "conflict", out
    assert not out.get("passages", [])
    assert out["parts"][0]["decision"] == "conflict"
    assert not out["parts"][0].get("passages", [])
    assert out["parts"][0]["conflict"]
(client, seeded) -> None:  # noqa: ANN001
    h = await login(client, MANAGER)
    first = await upload(
        client,
        h,
        title="Booking guide",
        doc_type="policy",
        text="# Booking process\nThe booking token is 2 percent of the agreement value.",
    )
    second = await upload(
        client,
        h,
        title="Revised booking guide",
        doc_type="policy",
        text="# Booking process\nThe booking token is 5 percent of the agreement value.",
    )
    for doc in (first, second):
        await client.post(
            f"/api/knowledge/{doc['id']}/verify", headers=h, json={"status": "verified"}
        )

    out = await ask(client, "rag-conflict", "What is the booking token amount?")
    assert out["status"] == "conflict", out
    assert not out.get("passages", [])
    assert out["parts"][0]["decision"] == "conflict"
    assert not out["parts"][0].get("passages", [])
    assert out["parts"][0]["conflict"]
