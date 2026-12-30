"""Sign-in with a second step, guided setup and settings, connections, follow-up messages,
provider webhooks, the voice bridge, and the operator commands."""

import base64
import hashlib
import hmac
import json
import time
from datetime import UTC, datetime, timedelta

import httpx
import jwt
import pytest
from conftest import ADMIN, AGENT, MANAGER, OTHER_WS, WS, as_live, login, make_workspace
from sqlalchemy import func, select, text, update

from app import auth, mfa, provision, secretbox, tokens, worker
from app import db as D
from app.followups import service as followups
from app.models import (
    Consent,
    FollowUp,
    Lead,
    LlmKey,
    MessageTemplate,
    OutboundMessage,
    Property,
    TeamMember,
    Workspace,
)
from app.providers import messaging, registry, store
from app.settings import get_settings
from app.voice import tts_bridge


@pytest.fixture
def env(monkeypatch):  # noqa: ANN001, ANN201
    """Change server settings for one test."""

    def set_(**kw: str) -> None:
        for k, v in kw.items():
            monkeypatch.setenv(k, v)
        get_settings.cache_clear()

    yield set_
    monkeypatch.undo()
    get_settings.cache_clear()


# ---------------------------------------------------------------- demo and production boundary


async def test_demo_seed_is_blocked_in_production(seeded, env) -> None:  # noqa: ANN001
    from app.demo import seed

    env(ENVIRONMENT="production")
    with pytest.raises(RuntimeError, match="Demo data seeding is disabled in production"):
        await seed.seed_all(seeded)


async def test_demo_delete_is_blocked_before_mutation_in_production(seeded, env) -> None:  # noqa: ANN001
    from app.demo import seed

    before = await seeded.scalar(select(func.count()).select_from(Property))
    env(ENVIRONMENT="production")
    with pytest.raises(RuntimeError, match="Demo data reset is disabled in production"):
        await seed.delete_demo(seeded)
    after = await seeded.scalar(select(func.count()).select_from(Property))
    assert after == before


# ---------------------------------------------------------------- sign-in


async def test_two_step_sign_in(client, seeded, env) -> None:  # noqa: ANN001
    env(MFA_REQUIRED_ROLES="admin")
    await seeded.execute(update(TeamMember).where(TeamMember.role == "admin").values(is_demo=False))
    await seeded.commit()
    creds = {"email": ADMIN[0], "password": ADMIN[1]}
    r = (await client.post("/api/auth/login", json=creds)).json()
    assert r["setup_two_step"] is True
    h = {"Authorization": f"Bearer {r['token']}"}
    # Until it is set up, this account can do nothing else.
    blocked = await client.get("/api/leads", headers=h)
    assert blocked.status_code == 403 and blocked.json()["detail"]["code"] == "mfa_required"
    setup = (await client.post("/api/auth/mfa/setup", headers=h)).json()
    assert setup["uri"].startswith("otpauth://totp/ESTARA:")
    assert (
        await client.post("/api/auth/mfa/enable", headers=h, json={"code": "000000"})
    ).status_code == 422
    code = mfa.code_at(setup["secret"])
    r = await client.post("/api/auth/mfa/enable", headers=h, json={"code": code})
    assert r.status_code == 200
    new = {"Authorization": f"Bearer {r.json()['token']}"}
    assert (await client.get("/api/leads", headers=new)).status_code == 200
    assert (await client.get("/api/auth/me", headers=h)).status_code == 401  # old session ended

    r = (await client.post("/api/auth/login", json=creds)).json()
    assert r["two_step_required"] and "token" not in r
    # The challenge is not a session, and a used code cannot be used again.
    fake = {"Authorization": f"Bearer {r['challenge']}"}
    assert (await client.get("/api/auth/me", headers=fake)).status_code == 401
    body = {"challenge": r["challenge"], "code": code}
    assert (await client.post("/api/auth/login/code", json=body)).status_code == 401
    body["code"] = mfa.code_at(setup["secret"], time.time() + 30)
    assert (await client.post("/api/auth/login/code", json=body)).status_code == 200
    stored = await seeded.scalar(
        select(TeamMember.mfa_secret_enc).where(TeamMember.email == ADMIN[0])
    )
    assert setup["secret"] not in stored


async def test_code_guessing_is_limited(client, seeded) -> None:  # noqa: ANN001
    m = await seeded.scalar(select(TeamMember).where(TeamMember.email == ADMIN[0]))
    m.mfa_secret_enc = secretbox.seal(mfa.new_secret(), WS, f"mfa:{m.id}")
    m.mfa_enabled = True
    await seeded.commit()
    r = await client.post("/api/auth/login", json={"email": ADMIN[0], "password": ADMIN[1]})
    body = {"challenge": r.json()["challenge"], "code": "123456"}
    codes = [(await client.post("/api/auth/login/code", json=body)).status_code for _ in range(8)]
    assert codes == [401] * 6 + [429] * 2


async def test_sign_out_everywhere(client, seeded) -> None:  # noqa: ANN001
    a, b = await login(client, MANAGER), await login(client, MANAGER)
    assert (await client.post("/api/auth/sign-out-everywhere", headers=a)).status_code == 200
    assert (await client.get("/api/auth/me", headers=b)).status_code == 401


async def test_one_email_in_two_companies_chooses(client, seeded, owner) -> None:  # noqa: ANN001
    await make_workspace(owner, OTHER_WS, "other-client", demo=False)
    async with D.sessionmaker()() as s:
        await D.set_workspace(s, OTHER_WS)
        s.add(
            TeamMember(
                email=MANAGER[0],
                full_name="M",
                role="manager",
                password_hash=auth.hash_password(MANAGER[1]),
            )
        )
        await s.commit()
    creds = {"email": MANAGER[0], "password": MANAGER[1]}
    r = (await client.post("/api/auth/login", json=creds)).json()
    assert {w["slug"] for w in r["choose_workspace"]} == {"demo", "other-client"}
    r = (await client.post("/api/auth/login", json=creds | {"workspace": "other-client"})).json()
    h = {"Authorization": f"Bearer {r['token']}"}
    assert (await client.get("/api/leads", headers=h)).json()["total"] == 0


SUPA = "https://proj.supabase.co"
SUPA_SECRET = "legacy-shared-secret-0123456789-0123456789"


def supa_token(email: str, **over) -> str:  # noqa: ANN003
    claims = {
        "sub": "33333333-3333-4333-8333-333333333333",
        "aud": "authenticated",
        "iss": f"{SUPA}/auth/v1",
        "exp": datetime.now(UTC) + timedelta(minutes=5),
        "email": email,
        "aal": "aal2",
    }
    return jwt.encode(claims | over, over.pop("_key", SUPA_SECRET), "HS256")


async def test_supabase_sign_in(client, seeded, env, monkeypatch) -> None:  # noqa: ANN001
    env(
        AUTH_MODE="supabase",
        SUPABASE_URL=SUPA,
        SUPABASE_ANON_KEY="anon",
        SUPABASE_JWT_SECRET=SUPA_SECRET,
        MFA_REQUIRED_ROLES="admin,manager",
    )
    await seeded.execute(update(TeamMember).values(is_demo=False))
    await seeded.commit()

    async def go(token: str) -> httpx.Response:
        return await client.post("/api/auth/exchange", json={"access_token": token})

    async def fine() -> None:
        return None

    monkeypatch.setattr(auth, "_linking_is_safe", fine)
    r = await client.post("/api/auth/login", json={"email": ADMIN[0], "password": ADMIN[1]})
    assert r.status_code == 409  # one way in, not two
    good = supa_token(ADMIN[0])
    for bad in (
        good[:-4] + "aaaa",
        supa_token(ADMIN[0], aud="anon"),
        supa_token(ADMIN[0], iss="https://evil.example/auth/v1"),
        supa_token(ADMIN[0], exp=datetime.now(UTC) - timedelta(minutes=1)),
        jwt.encode({"sub": "x"}, "", "none"),
    ):
        assert (await go(bad)).status_code == 401
    assert (await go(supa_token("stranger@example.com"))).status_code == 403
    one = (await go(supa_token(ADMIN[0], aal="aal1"))).json()
    assert one == {"supabase_two_step_required": True}
    r = await go(good)
    assert r.status_code == 200 and r.json()["setup_two_step"] is False
    # The seat now belongs to that Supabase user; another one with the same email is refused.
    other = supa_token(ADMIN[0], sub="44444444-4444-4444-8444-444444444444")
    assert (await go(other)).status_code == 403


async def test_open_sign_up_cannot_claim_a_seat(client, seeded, env, monkeypatch) -> None:  # noqa: ANN001
    env(
        AUTH_MODE="supabase",
        SUPABASE_URL=SUPA,
        SUPABASE_ANON_KEY="anon",
        SUPABASE_JWT_SECRET=SUPA_SECRET,
    )
    conf = {"disable_signup": False, "mailer_autoconfirm": True}
    real = httpx.AsyncClient
    fake = httpx.MockTransport(lambda _r: httpx.Response(200, json=conf))
    monkeypatch.setattr(auth.httpx, "AsyncClient", lambda **kw: real(transport=fake))
    body = {"access_token": supa_token(AGENT[0])}
    r = await client.post("/api/auth/exchange", json=body)
    assert r.status_code == 403 and "public sign-up" in r.json()["detail"]
    conf["disable_signup"] = True
    assert (await client.post("/api/auth/exchange", json=body)).status_code == 200


# ---------------------------------------------------------------- setup and settings


async def test_setup_is_checked_from_facts(client, seeded) -> None:  # noqa: ANN001
    h = await login(client, ADMIN)
    s = (await client.get("/api/workspace/setup", headers=h)).json()
    done = {x["key"]: x["done"] for x in s["steps"]}
    assert done["inventory"] and done["team"]
    assert not any(done[k] for k in ("keys", "voice", "dograh", "number", "test_call", "company"))
    assert s["ready"] is False
    r = await client.post("/api/workspace/activate", headers=h)
    assert r.status_code == 409 and "Not ready yet" in r.json()["detail"]
    # Things ESTARA can check cannot be ticked by hand; the rest need a named person.
    body = {"key": "phone_call", "done": True}
    assert (
        await client.post("/api/workspace/setup/sign-off", headers=h, json=body)
    ).status_code == 422
    body = {"key": "dpa", "done": True}
    s = (await client.post("/api/workspace/setup/sign-off", headers=h, json=body)).json()
    item = next(i for i in s["gate"] if i["key"] == "dpa")
    assert item["done"] and item["by"] == ADMIN[0]


async def test_settings_rules(client, seeded) -> None:  # noqa: ANN001
    h = await login(client, ADMIN)

    async def put(**kw) -> httpx.Response:  # noqa: ANN003
        return await client.put("/api/workspace/settings", headers=h, json=kw)

    before = (await client.get("/api/workspace/settings", headers=h)).json()
    assert before["call_rules"]["recording_enabled"] is False
    assert before["recording_retention_days"] == 90 and before["retention"]["transcript"] == 365
    assert before["retention"]["audit"] == 730
    assert (await put(recording_retention_days=91)).status_code == 422
    assert (await put(recording_enabled=True)).status_code == 409  # needs the confirmation
    r = await put(recording_enabled=True, recording_acknowledged=True, recording_retention_days=30)
    assert r.status_code == 200 and "record it?" in r.json()["disclosure_preview"]
    assert r.json()["set_up_agent_again"] is True
    assert (await put(disclosure="Hello, how can I help you today?")).status_code == 422
    assert (await put(transfer_number="12345")).status_code == 422
    assert (await put(timezone="Mars/Base")).status_code == 422
    r = (await put(company_name="Acme Homes", market="IN", timezone="Asia/Kolkata")).json()
    assert "Acme Homes" in r["disclosure_preview"]
    m = await login(client, MANAGER)
    r = await client.put("/api/workspace/settings", headers=m, json={"market": "US"})
    assert r.status_code == 403


async def test_visit_hours_are_the_companys_own(client, seeded) -> None:  # noqa: ANN001
    h = await login(client, ADMIN)
    p = await seeded.scalar(select(Property).where(Property.project_id.is_not(None)).limit(1))
    url = f"/api/visits/slots/{p.id}"
    before = (await client.get(url, headers=h)).json()
    assert before and not any("Sunday" in s["time"] for s in before)
    rules = {"weekdays": [6], "times": ["09:30", "18:00"], "per_slot": 5}
    r = await client.put("/api/settings/visit_rules", headers=h, json={"value": rules})
    assert r.status_code == 200
    after = (await client.get(url, headers=h)).json()
    assert after and all(s["time"].startswith("Sunday") and s["left"] == 5 for s in after)
    assert {s["time"].split(", ")[1] for s in after} == {"9:30 AM", "6 PM"}
    bad = {"weekdays": [9], "times": ["25:00"], "per_slot": 0}
    r = await client.put("/api/settings/visit_rules", headers=h, json={"value": bad})
    assert r.status_code == 422


# ---------------------------------------------------------------- connections


async def test_a_connection_from_empty_to_healthy(client, seeded, monkeypatch) -> None:  # noqa: ANN001
    answer = {"status": 200, "body": {"projects": []}}
    seen: list[httpx.Request] = []

    def handle(r: httpx.Request) -> httpx.Response:
        seen.append(r)
        return httpx.Response(answer["status"], json=answer["body"])

    monkeypatch.setattr(registry, "transport", httpx.MockTransport(handle))
    h = await login(client, ADMIN)

    async def put(key: str, **values) -> httpx.Response:  # noqa: ANN003
        return await client.put(f"/api/integrations/{key}", headers=h, json={"values": values})

    cards = (await client.get("/api/integrations", headers=h)).json()["services"]
    assert {c["state"] for c in cards} == {"not_configured"}
    r = await client.post("/api/integrations/deepgram/test", headers=h)
    assert r.status_code == 409
    r = await put("deepgram", api_key="dg_live_secret_1234")
    assert r.json()["state"] == "healthy"
    key = next(f for f in r.json()["fields"] if f["key"] == "api_key")
    assert key["value"] is None and key["saved"].endswith("1234") and "secret" not in key["saved"]
    assert seen[-1].headers["authorization"] == "Token dg_live_secret_1234"
    for status, body, state in (
        (401, {"err_msg": "Invalid credentials"}, "authentication_failed"),
        (402, {"err_msg": "out of credits"}, "quota_exhausted"),
        (429, {"message": "slow down"}, "degraded"),
        (503, {"message": "maintenance"}, "temporarily_unavailable"),
    ):
        answer.update(status=status, body=body)
        r = await client.post("/api/integrations/deepgram/test", headers=h)
        assert r.json()["state"] == state, r.text
    # A blank secret keeps the saved one; an unknown field is refused.
    answer.update(status=200)
    assert (await put("deepgram", language="en", api_key="")).json()["state"] == "healthy"
    assert (await store.load(seeded, "deepgram"))["api_key"] == "dg_live_secret_1234"
    assert (await put("deepgram", colour="red")).status_code == 422
    assert "dg_live_secret" not in (await client.get("/api/integrations", headers=h)).text
    log = (await client.get("/api/integrations/deepgram/history", headers=h)).json()
    assert len(log) >= 6 and "dg_live_secret" not in json.dumps(log)
    assert (await client.delete("/api/integrations/deepgram", headers=h)).status_code == 200
    assert await store.load(seeded, "deepgram") is None


async def test_a_saved_key_does_not_follow_a_new_address(client, seeded, monkeypatch) -> None:  # noqa: ANN001
    seen: list[str] = []

    def handle(r: httpx.Request) -> httpx.Response:
        seen.append(r.url.host)
        return httpx.Response(200, json=[])

    monkeypatch.setattr(registry, "transport", httpx.MockTransport(handle))
    h, url = await login(client, ADMIN), "/api/integrations/dograh"
    v = {"base_url": "https://dograh.example.com", "api_key": "dg_key_00000001"}
    assert (await client.put(url, headers=h, json={"values": v})).status_code == 200
    moved = {"values": {"base_url": "https://attacker.example.net"}}
    assert (await client.put(url, headers=h, json=moved)).status_code == 422
    assert set(seen) == {"dograh.example.com"}


async def test_private_addresses_are_refused_on_a_public_server(client, seeded, env) -> None:  # noqa: ANN001
    env(ALLOW_PRIVATE_PROVIDER_URLS="false")
    h = await login(client, ADMIN)
    for base in ("http://dograh.example.com", "https://127.0.0.1", "https://169.254.169.254"):
        v = {"values": {"base_url": base, "api_key": "k" * 12}}
        r = await client.put("/api/integrations/dograh", headers=h, json=v)
        assert r.status_code == 422, base


# ---------------------------------------------------------------- the voice bridge


async def test_rumik_speaks_for_dograh(client, seeded, monkeypatch) -> None:  # noqa: ANN001
    calls: list[dict] = []
    answers = [503, 200, 200]

    def handle(r: httpx.Request) -> httpx.Response:
        assert r.headers["authorization"] == "Bearer rk-key-0001"
        calls.append(json.loads(r.content))
        code = answers.pop(0) if answers else 200
        return httpx.Response(code, content=b"\x01\x02" * 700)

    monkeypatch.setattr(tts_bridge, "transport", httpx.MockTransport(handle))
    token = await tokens.issue(seeded, "tts", "t")
    await store.save(seeded, "rumik", {"speaker": "aisha"}, {"api_key": "rk-key-0001"}, "t")
    await seeded.commit()
    h, url = {"Authorization": f"Bearer {token}"}, "/api/voice/tts/v1/audio/speech"
    body = {
        "input": "Hello there.",
        "model": "mulberry",
        "voice": "estara",
        "response_format": "pcm",
    }
    assert (await client.post(url, json=body)).status_code == 401
    r = await client.post(url, headers=h, json=body)
    assert r.status_code == 200 and len(r.content) == 1400 and len(calls) == 2  # one retry
    assert calls[-1]["model"] == "mulberry" and calls[-1]["speaker"] == "aisha"
    assert calls[-1]["audio_format"] == "pcm"
    calls.clear()
    long = " ".join(["This is one sentence of many."] * 150)
    r = await client.post(url, headers=h, json=body | {"input": long[:3990]})
    assert len(calls) == 3 and all(len(c["text"]) <= 2000 for c in calls)
    assert " ".join(c["text"] for c in calls) == long[:3990].strip()
    answers[:] = [402]
    r = await client.post(url, headers=h, json=body)
    assert r.status_code == 502


# ---------------------------------------------------------------- follow-up messages


@pytest.fixture
async def buyer(seeded, owner):  # noqa: ANN001, ANN201
    """A buyer in an Australian client's workspace, with approved templates."""
    await as_live(owner, seeded)
    async with owner.begin() as c:
        await c.execute(text("UPDATE workspaces SET market = 'AU', timezone = 'Australia/Sydney'"))
    from app import workspace

    await workspace.use(seeded, WS)
    lead = Lead(
        source="manual",
        full_name="Mia Chen",
        phone="+61400111222",
        email="mia@example.com",
        status="new",
    )
    seeded.add(lead)
    await seeded.execute(update(MessageTemplate).values(approved=True))
    await seeded.commit()
    return lead


async def agree(db, lead, *channels: str) -> None:  # noqa: ANN001
    for c in channels:
        await followups.record_consent(db, lead, c, "granted", method="staff", evidence="said yes")
    await db.commit()


async def test_no_message_without_agreement(client, buyer, seeded) -> None:  # noqa: ANN001
    h = await login(client, MANAGER)
    url = f"/api/leads/{buyer.id}"
    at = {"channel": "whatsapp", "scheduled_at": datetime.now(UTC).isoformat()}
    r = await client.post(f"{url}/messages", headers=h, json=at)
    assert r.status_code == 409 and "not agreed" in r.json()["detail"]
    yes = {"kind": "whatsapp", "status": "granted", "evidence": "Asked me by phone"}
    assert (await client.post(f"{url}/consents", headers=h, json=yes)).status_code == 200
    r = await client.post(f"{url}/messages", headers=h, json=at)
    assert r.status_code == 200
    again = await client.post(f"{url}/messages", headers=h, json=at)
    assert again.json()["id"] == r.json()["id"]  # the same message, not a second one
    # Two messages for an enquiry in 30 days, then a person must call.
    await agree(seeded, buyer, "email", "sms")
    codes = [
        (await client.post(f"{url}/messages", headers=h, json=at | {"channel": c})).status_code
        for c in ("email", "sms")
    ]
    assert codes == [200, 409]


async def test_sending_replies_and_silence(buyer, seeded, monkeypatch) -> None:  # noqa: ANN001
    db, sent = seeded, []

    def handle(r: httpx.Request) -> httpx.Response:
        sent.append(r)
        return httpx.Response(200, json={"messages": [{"id": "wamid.1"}]})

    monkeypatch.setattr(messaging, "transport", httpx.MockTransport(handle))
    await store.save(
        db,
        "whatsapp",
        {"phone_number_id": "1234567890"},
        {"access_token": "EAAB-token", "app_secret": "meta-secret"},
        "t",
    )
    await agree(db, buyer, "whatsapp")
    m, why = await followups.schedule(db, buyer, channel="whatsapp", when=datetime.now(UTC))
    assert why is None
    await db.commit()
    out = await worker.one_workspace(WS)
    assert out["messages"] == {"sent": 1} and len(sent) == 1
    body = json.loads(sent[0].content)
    assert body["type"] == "template" and body["to"] == "61400111222"
    assert (await worker.one_workspace(WS))["messages"] == {}  # never twice
    await db.execute(update(OutboundMessage).values(sent_at=datetime.now(UTC) - timedelta(days=4)))
    await db.commit()
    assert (await worker.one_workspace(WS))["silence"] == {"interrupted": 0, "no_reply": 1}
    assert (await worker.one_workspace(WS))["silence"]["no_reply"] == 0
    note = await db.scalar(select(FollowUp.note).where(FollowUp.lead_id == buyer.id))
    assert "call them" in note
    assert m.id


async def test_failures_retry_then_go_to_a_person(buyer, seeded) -> None:  # noqa: ANN001
    db = seeded
    await agree(db, buyer, "email")
    m, _ = await followups.schedule(db, buyer, channel="email", when=datetime.now(UTC))
    await db.commit()

    async def down(_db, _m) -> str:  # noqa: ANN001
        raise messaging.SendError("mail server busy", retry=True)

    states = [await followups.send(db, m.id, {"email": down}) for _ in range(3)]
    assert states == ["scheduled", "scheduled", "failed"] and m.attempts == 3
    assert await followups.send(db, m.id, {"email": down}) == "skipped"
    assert m.no_reply_task_id is not None

    # Opting out after scheduling stops the message even at the last moment.
    m2, _ = await followups.schedule(
        db, buyer, channel="email", when=datetime.now(UTC) + timedelta(days=1)
    )
    await db.commit()
    await followups.record_consent(db, buyer, "email", "withdrawn", method="staff", evidence="no")
    await db.commit()
    assert m2.status == "cancelled"


def _meta(body: dict, secret: str = "meta-secret") -> dict:
    raw = json.dumps(body).encode()
    sig = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return {"content": raw, "headers": {"x-hub-signature-256": sig}}


async def test_whatsapp_replies(client, buyer, seeded) -> None:  # noqa: ANN001
    db, url = seeded, "/api/webhooks/whatsapp/demo"
    said = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "messages": [
                                {
                                    "id": "wamid.in1",
                                    "from": "61400111222",
                                    "type": "text",
                                    "text": {"body": "STOP"},
                                }
                            ]
                        }
                    }
                ]
            }
        ]
    }
    assert (await client.post(url, **_meta(said))).status_code == 404  # not connected
    await store.save(
        db,
        "whatsapp",
        {"phone_number_id": "1234567890"},
        {"access_token": "EAAB-token", "app_secret": "meta-secret"},
        "t",
    )
    await agree(db, buyer, "whatsapp")
    assert (await client.post(url, **_meta(said, "wrong"))).status_code == 401
    assert (await client.post(url, json=said)).status_code == 401
    for _ in range(3):
        assert (await client.post(url, **_meta(said))).status_code == 200
    assert await followups.consent_for(db, buyer, "whatsapp") == "withdrawn"
    n = await db.scalar(
        select(func.count()).select_from(Consent).where(Consent.status == "withdrawn")
    )
    assert n == 1  # three deliveries, one effect
    _, why = await followups.schedule(db, buyer, channel="whatsapp", when=datetime.now(UTC))
    assert "opted out" in why

    from app.routers.webhooks import verify_token

    q = {
        "hub.mode": "subscribe",
        "hub.challenge": "42",
        "hub.verify_token": verify_token("meta-secret"),
    }
    assert (await client.get(url, params=q)).text == "42"
    assert (await client.get(url, params=q | {"hub.verify_token": "x"})).status_code == 403


async def test_twilio_delivery_reports_and_replies(client, buyer, seeded, env) -> None:  # noqa: ANN001
    env(PUBLIC_BASE_URL="https://estara.example.com")
    db, url = seeded, "/api/webhooks/twilio/demo"
    await store.save(
        db,
        "twilio",
        {"account_sid": "AC" + "0" * 32, "sms_from": "+61400000000"},
        {"auth_token": "tw-secret"},
        "t",
    )
    await agree(db, buyer, "sms")

    async def post(form: dict, token: str = "tw-secret") -> httpx.Response:
        signed = "https://estara.example.com" + url + "".join(k + form[k] for k in sorted(form))
        sig = hmac.new(token.encode(), signed.encode(), hashlib.sha1).digest()
        h = {"x-twilio-signature": base64.b64encode(sig).decode()}
        return await client.post(url, data=form, headers=h)

    reply = {"MessageSid": "SM1", "From": "+61400111222", "Body": "Yes please call me"}
    assert (await post(reply, "nope")).status_code == 401
    for _ in range(2):
        assert (await post(reply)).status_code == 200
    notes = list(await db.scalars(select(FollowUp.note).where(FollowUp.lead_id == buyer.id)))
    assert notes == ["Replied by sms: Yes please call me"]


async def test_templates_need_an_administrator(client, seeded) -> None:  # noqa: ANN001
    h, m = await login(client, ADMIN), await login(client, MANAGER)
    t = (await client.get("/api/messages", headers=m)).json()["templates"]
    assert t and not any(x["approved"] for x in t)  # none is approved out of the box
    mail = next(x for x in t if x["channel"] == "email")
    url = f"/api/messages/templates/{mail['id']}"
    body = {k: mail[k] for k in ("subject", "body", "name", "language", "variables")}
    body["approved"] = True
    assert (await client.put(url, headers=m, json=body)).status_code == 403
    assert (await client.put(url, headers=h, json=body)).status_code == 200
    r = await client.put(url, headers=h, json=body | {"body": "Hello {{name}}, buy now please"})
    assert r.status_code == 422 and "STOP" in r.json()["detail"]


@pytest.mark.parametrize(
    ("said", "expect"),
    [
        ("tomorrow evening", "2027-03-11T17:00"),
        ("next Tuesday", "2027-03-16T10:00"),
        ("in two weeks", "2027-03-24T10:00"),
        ("next month", "2027-04-09T10:00"),
        ("15 March at 3 pm", "2027-03-15T15:00"),
        ("2027-05-01", "2027-05-01T10:00"),
        ("April", "2027-04-01T10:00"),
        ("whenever", None),
        ("", None),
    ],
)
def test_dates_as_people_say_them(said: str, expect: str | None) -> None:
    from zoneinfo import ZoneInfo

    dubai = ZoneInfo("Asia/Dubai")
    now = datetime(2027, 3, 10, 12, 0, tzinfo=dubai)  # a Wednesday
    got = followups.parse_when(said, None, now)
    assert (got and got.astimezone(dubai).isoformat()[:16]) == expect


@pytest.mark.parametrize(
    ("said", "months"),
    [
        ("within three months", 3),
        ("6 months", 6),
        ("in 2-3 months", 3),
        ("a couple of years", 24),
        ("half a year", 6),
        ("in two weeks", 1),
        ("next year", 12),
        ("I don't know yet", None),
        ("right away", 1),
        ("just exploring", 24),
    ],
)
def test_timelines_as_people_say_them(said: str, months: int | None) -> None:
    from app.voice.tools import months_from

    assert months_from(said) == months


# ---------------------------------------------------------------- deals and meetings


async def test_a_deal_moves_the_enquiry(client, buyer, seeded) -> None:  # noqa: ANN001
    h = await login(client, MANAGER)
    p = await seeded.scalar(select(Property).limit(1))
    r = await client.post(
        "/api/deals", headers=h, json={"lead_id": str(buyer.id), "property_id": str(p.id)}
    )
    assert r.status_code == 200 and r.json()["amount"] == float(p.price_amount)
    board = (await client.get("/api/deals", headers=h)).json()
    won = next(s["key"] for s in board["stages"] if s["outcome"] == "won")
    r = await client.patch(f"/api/deals/{r.json()['id']}", headers=h, json={"stage": won})
    assert r.json()["closed_at"] and r.json()["outcome"] == "won"
    await seeded.refresh(buyer)
    assert buyer.status == "converted"
    r = await client.post(
        f"/api/leads/{buyer.id}/meetings",
        headers=h,
        json={"kind": "office", "starts_at": datetime.now(UTC).isoformat()},
    )
    mid = r.json()["id"]
    r = await client.patch(f"/api/meetings/{mid}", headers=h, json={"status": "held"})
    assert r.status_code == 200
    a = await login(client, AGENT)
    assert (await client.get("/api/meetings", headers=a)).json()[0]["status"] == "held"


async def test_a_new_time_is_shown_and_staff_confirm_it(client, buyer, seeded) -> None:  # noqa: ANN001
    from app.visits import service as visits

    h = await login(client, MANAGER)
    p = await seeded.scalar(select(Property).where(Property.project_id.is_not(None)).limit(1))
    slots = await visits.open_slots(seeded, p.project)
    await seeded.refresh(buyer, ["preferences", "agent"])
    v = await visits.book(seeded, buyer, p, slots[0].id, actor="ai")
    await seeded.commit()
    url = f"/api/visits/{v.id}"
    assert (await client.patch(url, headers=h, json={"status": "confirmed"})).status_code == 200
    await seeded.refresh(v)
    await visits.request_new_time(seeded, v, p, slots[1].id, actor="ai")
    await seeded.commit()
    rows = (await client.get("/api/visits?status=reschedule_requested&days=60", headers=h)).json()
    assert [r["id"] for r in rows] == [str(v.id)]
    assert rows[0]["new_time"] == visits.label(slots[1].starts_at, p.city) != rows[0]["when"]
    r = (await client.patch(url, headers=h, json={"status": "confirmed"})).json()
    assert r["status"] == "confirmed" and r["new_time"] is None and r["confirmed_by"]
    assert r["when"] == rows[0]["new_time"]
    a = (await client.get("/api/analytics", headers=h)).json()
    funnel = {x["stage"]: x["count"] for x in a["funnel"]}
    assert funnel["Asked for a visit"] == 1 and funnel["Visited"] == 0


# ---------------------------------------------------------------- operator commands


async def test_a_new_client_starts_clean(client, seeded, owner) -> None:  # noqa: ANN001
    out = await provision.create(
        "acme-homes", "Acme Homes", market="GB", admin_email="it@acme.example", admin_name="Ann"
    )
    password = out["next"].rsplit(" ", 1)[1]
    h = await login(client, ("it@acme.example", password))
    me = (await client.get("/api/auth/me", headers=h)).json()
    assert me["workspace"]["company"] == "Acme Homes" and me["workspace"]["is_demo"] is False
    assert (await client.get("/api/leads", headers=h)).json()["total"] == 0
    assert (await client.get("/api/properties", headers=h)).json()["total"] == 0
    s = (await client.get("/api/workspace/settings", headers=h)).json()
    assert s["market"] == "GB" and s["call_rules"]["recording_enabled"] is False
    await provision._status("acme-homes", "suspended")
    assert (await client.get("/api/auth/me", headers=h)).status_code == 401


async def test_the_master_key_can_be_rotated(seeded, env) -> None:  # noqa: ANN001
    old = get_settings().secrets_encryption_key.get_secret_value()
    seeded.add_all(
        [
            LlmKey(
                provider="groq",
                name="a",
                secret_enc=secretbox.seal("gsk_one", WS, "llm-key"),
                last4="_one",
                fingerprint="a",
                priority=1,
            ),
            LlmKey(
                provider="groq",
                name="b",
                secret_enc="",
                last4="gone",
                fingerprint="b",
                priority=2,
                revoked_at=datetime.now(UTC),
            ),
        ]
    )
    await store.save(seeded, "deepgram", {}, {"api_key": "dg_one_1234"}, "t")
    await seeded.commit()
    env(
        SECRETS_ENCRYPTION_KEY="brand-new-key-0123456789-0123456789-abcdef",
        SECRETS_ENCRYPTION_KEYS_OLD=old,
    )
    assert await provision.rotate_secrets() == {"workspaces": 1, "re_encrypted": 2}
    env(SECRETS_ENCRYPTION_KEYS_OLD="")  # the old key can now be thrown away
    seeded.expire_all()
    assert (await store.load(seeded, "deepgram"))["api_key"] == "dg_one_1234"
    k = await seeded.scalar(select(LlmKey).where(LlmKey.name == "a"))
    assert secretbox.open_(k.secret_enc, WS, "llm-key") == "gsk_one"


async def test_worker_rounds_do_not_overlap(seeded) -> None:  # noqa: ANN001
    async with D.get_engine().connect() as other:
        assert await other.scalar(text("SELECT pg_try_advisory_lock(814202612)"))
        assert "skipped" in await worker.round_()
        await other.execute(text("SELECT pg_advisory_unlock(814202612)"))
    assert str(WS) in await worker.round_()
    assert str(WS) in await worker.round_()  # and the lock was given back


async def test_old_transcripts_are_removed(seeded) -> None:  # noqa: ANN001
    from app.models import Call

    now = datetime.now(UTC)
    for i, age in enumerate((366, 10)):
        seeded.add(
            Call(
                external_call_id=f"r{i}",
                provider="dograh",
                channel="phone",
                direction="inbound",
                status="ended",
                started_at=now - timedelta(days=age),
                transcript="Customer: hello",
                transcript_status="available",
            )
        )
    await seeded.commit()
    out = await worker.one_workspace(WS)
    assert out["retention"]["transcripts"] == 1
    seeded.expire_all()
    left = {c.external_call_id: c.transcript for c in await seeded.scalars(select(Call))}
    assert left == {"r0": None, "r1": "Customer: hello"}


async def test_health_says_nothing_private(client, seeded) -> None:  # noqa: ANN001
    assert (await client.get("/api/health/live")).status_code == 200
    r = await client.get("/api/health")
    assert "postgres" not in r.text.lower() and "secret" not in r.text.lower()
    assert await seeded.scalar(select(func.count()).select_from(Workspace)) == 1


def test_logs_are_one_json_object_per_line() -> None:
    import json
    import logging

    from app.logs import JsonLines

    r = logging.LogRecord("estara", logging.WARNING, "", 0, 'slow "%s"\nline', ("x",), None)
    r.fields = {"request_id": "abc", "ms": 3100}
    line = JsonLines().format(r)
    assert "\n" not in line
    row = json.loads(line)
    assert (row["level"], row["request_id"], row["ms"]) == ("WARNING", "abc", 3100)
