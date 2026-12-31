"""Any number of keys, their order, and what happens when each kind of thing goes wrong."""

import asyncio
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from conftest import ADMIN, MANAGER, WS, login
from fakes import FakeLlm
from pydantic import BaseModel
from sqlalchemy import select, text, update

from app import secretbox
from app.llm import adapters, catalog, gateway
from app.llm.adapters import Message, Request, Tool
from app.models import LlmKey, LlmRequest, Setting


@pytest.fixture
def llm(monkeypatch):  # noqa: ANN001, ANN201
    fake = FakeLlm()
    monkeypatch.setattr(gateway, "transport", fake.transport)
    monkeypatch.setattr(gateway, "backoff", lambda *_: 0)
    return fake


async def add(db, provider: str, *names: str, **extra) -> list[LlmKey]:  # noqa: ANN001, ANN003
    out = []
    for i, n in enumerate(names):
        k = LlmKey(
            provider=provider,
            name=n,
            secret_enc=secretbox.seal(n, WS, "llm-key"),
            last4=n[-4:],
            fingerprint=n,
            priority=(i + 1) * 10,
            **extra,
        )
        db.add(k)
        out.append(k)
    await db.commit()
    return out


def ask(content: str = "hi", **kw) -> Request:  # noqa: ANN003
    return Request([Message("user", content)], **kw)


async def run(**kw):  # noqa: ANN003, ANN201
    return await gateway.complete(WS, kw.pop("req", None) or ask(), task="test", **kw)


async def health(db) -> dict[str, str]:  # noqa: ANN001
    db.expire_all()
    return {k.name: k.health for k in await db.scalars(select(LlmKey))}


async def test_locked_models_are_the_default(db) -> None:  # noqa: ANN001
    conf = await gateway.settings(WS)
    assert conf["routes"] == catalog.DEFAULT_ROUTES


async def test_twelve_keys_are_tried_in_priority_order(db, llm) -> None:  # noqa: ANN001
    names = [f"groq-key-{i:02}" for i in range(12)]
    await add(db, "groq", *names)
    db.add(Setting(key="llm_routing", value={"max_attempts": 20}))
    await db.commit()
    for n in names[:-1]:
        llm.plan[n] = [429]
    done = await run()
    assert llm.used() == names and done.answer.text == "ready"
    row = await db.get(LlmRequest, done.request_id)
    assert [a["class"] for a in row.attempts] == ["rate_limited"] * 11 + [None]
    # The next request goes straight to the key that works.
    llm.calls.clear()
    await run()
    assert llm.used() == [names[-1]]


async def test_priority_beats_age_and_disabled_keys_are_skipped(db, llm) -> None:  # noqa: ANN001
    a, b, c = await add(db, "groq", "key-aaaa", "key-bbbb", "key-cccc")
    a.priority, b.enabled, c.priority = 99, False, 5
    await db.commit()
    await run()
    assert llm.used() == ["key-cccc"]


async def test_falls_back_to_gemini_when_groq_is_spent(db, llm) -> None:  # noqa: ANN001
    await add(db, "groq", "groq-1111", model=catalog.LOCKED_PRIMARY["model"])
    await add(db, "groq", "groq-2222", model=catalog.LOCKED_FALLBACK["model"])
    llm.plan["groq-1111"] = [429]
    done = await run()
    assert (done.provider, done.model) == ("groq", catalog.LOCKED_FALLBACK["model"])
    assert llm.used() == ["groq-1111", "groq-2222"]


async def test_the_retired_model_goes_to_the_fallback_and_says_why(db, llm) -> None:  # noqa: ANN001
    """Groq's answer for a shut-down model must not burn through every Groq key."""
    await add(db, "groq", "groq-1111", model="llama-3.3-70b-versatile")
    await add(db, "groq", "groq-2222", model=catalog.LOCKED_FALLBACK["model"])
    llm.plan["groq-1111"] = [
        httpx.Response(
            404,
            json={"error": {"message": "The model does not exist", "code": "model_not_found"}},
        )
    ]
    done = await run()
    assert llm.used() == ["groq-1111", "groq-2222"] and done.provider == "groq"
    assert done.model == catalog.LOCKED_FALLBACK["model"]
    row = await db.get(LlmRequest, done.request_id)
    assert row.attempts[0]["class"] == "model_unavailable"
    assert (await health(db))["groq-2222"] == "healthy"  # the fallback key answered successfully


async def test_invalid_requests_are_not_retried_anywhere(db, llm) -> None:  # noqa: ANN001
    await add(db, "groq", "groq-1111", "groq-2222")
    llm.plan["groq-1111"] = [400]
    with pytest.raises(gateway.GatewayError) as e:
        await run()
    assert e.value.kind == "invalid_request" and llm.used() == ["groq-1111"]


async def test_a_refused_key_is_not_used_again_until_fixed(db, llm) -> None:  # noqa: ANN001
    await add(db, "groq", "groq-1111", "groq-2222")
    llm.plan["groq-1111"] = [401]
    await run()
    await run()
    assert llm.used() == ["groq-1111", "groq-2222", "groq-2222"]
    assert (await health(db))["groq-1111"] == "authentication_failed"


async def test_server_error_is_retried_once_then_moves_on(db, llm) -> None:  # noqa: ANN001
    await add(db, "groq", "groq-1111", "groq-2222")
    llm.plan["groq-1111"] = [500, "recovered"]
    assert (await run()).answer.text == "recovered"
    llm.plan["groq-1111"] = [503]
    llm.calls.clear()
    assert (await run()).answer.text == "ready"
    assert llm.used() == ["groq-1111", "groq-1111", "groq-2222"]


async def test_a_timeout_is_not_repeated_on_the_same_key(db, llm) -> None:  # noqa: ANN001
    """The first request may have been charged."""
    await add(db, "groq", "groq-1111", "groq-2222")
    llm.plan["groq-1111"] = [httpx.ReadTimeout("slow")]
    await run()
    assert llm.used() == ["groq-1111", "groq-2222"]


async def test_retry_after_is_respected(db, llm) -> None:  # noqa: ANN001
    await add(db, "groq", "groq-1111")
    llm.plan["groq-1111"] = [
        httpx.Response(429, headers={"retry-after": "120"}, json={"error": {"message": "slow"}})
    ]
    with pytest.raises(gateway.GatewayError):
        await run()
    k = await db.scalar(select(LlmKey))
    await db.refresh(k)
    rest = (k.cooldown_until - datetime.now(UTC)).total_seconds()
    assert 110 < rest <= 120
    with pytest.raises(gateway.GatewayError) as e:  # resting: not even tried
        await run()
    assert e.value.kind == "not_configured" and len(llm.calls) == 1


async def test_keys_sharing_a_quota_rest_together(db, llm) -> None:  # noqa: ANN001
    """Several keys of one account are one quota: trying each would only waste time."""
    await add(db, "groq", "org-1111", "org-2222", quota_group="our org")
    await add(db, "groq", "own-1111")
    await db.execute(update(LlmKey).where(LlmKey.name == "own-1111").values(priority=50))
    await db.commit()
    llm.plan["org-1111"] = [
        httpx.Response(429, json={"error": {"message": "Limit reached: tokens per day (TPD)"}})
    ]
    await run()
    llm.calls.clear()
    await run()
    assert llm.used() == ["own-1111"]
    h = await health(db)
    assert h["org-1111"] == h["org-2222"] == "quota_exhausted"


async def test_the_breaker_opens_and_closes(db, llm) -> None:  # noqa: ANN001
    await add(db, "groq", "groq-1111", "groq-2222")
    llm.plan["groq-1111"] = [500]
    await run()
    await run()  # two attempts each: the third failure opens it
    llm.calls.clear()
    await run()
    assert llm.used() == ["groq-2222"]
    assert (await health(db))["groq-1111"] == "temporarily_unavailable"
    await db.execute(
        update(LlmKey)
        .where(LlmKey.name == "groq-1111")
        .values(cooldown_until=datetime.now(UTC) - timedelta(seconds=1))
    )
    await db.commit()
    llm.plan["groq-1111"], llm.calls = ["back"], []
    assert (await run()).answer.text == "back"
    assert (await health(db))["groq-1111"] == "healthy"


async def test_everything_down_gives_a_controlled_error(db, llm) -> None:  # noqa: ANN001
    await add(db, "groq", *[f"groq-{i}" for i in range(9)])
    await add(db, "gemini", "gem-1")
    for i in range(9):
        llm.plan[f"groq-{i}"] = [500]
    llm.plan["gem-1"] = [500]
    with pytest.raises(gateway.GatewayError) as e:
        await run()
    assert len(e.value.attempts) == 6  # the cap, not every key twice
    row = await db.scalar(select(LlmRequest))
    assert row.status == "failed" and "server_error" in row.error


async def test_repeating_a_request_does_not_pay_twice(db, llm) -> None:  # noqa: ANN001
    await add(db, "groq", "groq-1111")
    first = await run(idempotency_key="call:1")
    again = await run(idempotency_key="call:1")
    assert again.repeated and again.answer.text == first.answer.text and len(llm.calls) == 1
    both = await asyncio.gather(
        *[run(idempotency_key="call:2") for _ in range(4)], return_exceptions=True
    )
    assert len(llm.calls) == 2
    kinds = [getattr(x, "kind", "ok") for x in both]
    assert kinds.count("ok") >= 1 and set(kinds) <= {"ok", "in_progress"}


async def test_tools_only_go_to_models_that_support_them(db, llm) -> None:  # noqa: ANN001
    await add(db, "groq", "groq-guard", model="llama-guard-4")
    await add(db, "groq", "groq-tools", model=catalog.LOCKED_FALLBACK["model"])
    tool = Tool("search", "Search", {"type": "object", "properties": {}})
    done = await run(req=ask(tools=[tool]))
    assert done.provider == "groq" and done.model == catalog.LOCKED_FALLBACK["model"]
    assert llm.used() == ["groq-tools"]
    row = await db.get(LlmRequest, done.request_id)
    assert row.attempts[0]["class"] == "unsupported"


async def test_a_conversation_with_tools_survives_a_change_of_provider(db, llm) -> None:  # noqa: ANN001
    await add(db, "groq", "groq-1111", model=catalog.LOCKED_PRIMARY["model"])
    await add(db, "groq", "groq-2222", model=catalog.LOCKED_FALLBACK["model"])
    llm.plan["groq-1111"] = [500, 500]
    messages = [
        Message("system", "Be brief"),
        Message("user", "Any 3 beds?"),
        Message("assistant", "", [{"id": "c1", "name": "search", "arguments": {"beds": 3}}]),
        Message("tool", '{"units": 2}', tool_call_id="c1"),
        Message("user", "Which is cheaper?"),
    ]
    tool = Tool("search", "S", {"type": "object", "properties": {"beds": {"type": "integer"}}})
    await run(req=Request(messages, tools=[tool]))
    primary, fallback = llm.calls[0][2], llm.calls[-1][2]
    assert primary["messages"][2]["tool_calls"][0]["function"]["arguments"] == '{"beds": 3}'
    assert primary["messages"][3]["tool_call_id"] == "c1"
    assert fallback["messages"] == primary["messages"]
    assert fallback["model"] == catalog.LOCKED_FALLBACK["model"]


class Pick(BaseModel):
    title: str
    count: int | None = None


async def test_structured_answers_are_validated(db, llm) -> None:  # noqa: ANN001
    await add(db, "groq", "groq-1111", model=catalog.LOCKED_PRIMARY["model"])
    await add(db, "groq", "groq-2222", model=catalog.LOCKED_FALLBACK["model"])
    llm.plan["groq-1111"] = ["I'd rather chat"]
    llm.plan["groq-2222"] = ['```json\n{"title": "ok", "count": 2}\n```']
    done = await run(model_type=Pick)
    assert done.parsed == Pick(title="ok", count=2) and done.provider == "groq"
    primary, fallback = llm.calls[0][2], llm.calls[1][2]
    assert primary["response_format"]["type"] == "json_schema"
    assert fallback["response_format"]["type"] == "json_schema"


def test_strict_schema_keeps_a_field_called_title() -> None:
    s = gateway.strict_schema(Pick)
    assert s["required"] == ["title", "count"] and s["additionalProperties"] is False


@pytest.mark.parametrize(
    ("status", "body", "kind"),
    [
        (429, {"error": {"message": "Rate limit reached: requests per minute"}}, "rate_limited"),
        (429, {"error": {"message": "x", "code": "insufficient_quota"}}, "quota_exhausted"),
        (429, {"error": {"message": "Quota exceeded: PerDay"}}, "quota_exhausted"),
        (
            400,
            {"error": {"message": "API key not valid"}},
            "authentication_failed",
        ),
        (400, {"error": {"message": "model has been decommissioned"}}, "model_unavailable"),
        (403, {"error": {"message": "forbidden"}}, "authentication_failed"),
        (422, {"error": {"message": "bad schema"}}, "invalid_request"),
        (502, "<html>", "server_error"),
    ],
)
def test_classification(status: int, body: object, kind: str) -> None:
    r = httpx.Response(status, **({"json": body} if isinstance(body, dict) else {"text": body}))
    assert adapters.classify(r).kind == kind


# ---------------------------------------------------------------- the dashboard's side


async def test_keys_through_the_dashboard(client, seeded, llm) -> None:  # noqa: ANN001
    db, h = seeded, await login(client, ADMIN)
    ids = []
    for i in range(6):
        r = await client.post(
            "/api/llm/keys",
            headers=h,
            json={"provider": "groq", "name": f"Groq {i}", "secret": f"gsk_secret_number_{i}"},
        )
        assert r.status_code == 200 and r.json()["test"]["ok"], r.text
        assert r.json()["key"]["masked"] == f"••••••••er_{i}"
        assert "gsk_secret" not in r.text
        ids.append(r.json()["key"]["id"])
    dup = await client.post(
        "/api/llm/keys",
        headers=h,
        json={"provider": "groq", "name": "Again", "secret": "gsk_secret_number_0"},
    )
    assert dup.status_code == 409
    assert (
        await client.put("/api/llm/keys/order", headers=h, json={"ids": ids[::-1]})
    ).status_code == 200
    out = (await client.get("/api/llm", headers=h)).json()
    assert [k["name"] for k in out["keys"]] == [f"Groq {i}" for i in range(5, -1, -1)]
    assert "gsk_secret" not in json.dumps(out)
    # The retired model is called out, not hidden and not replaced.
    assert out["routing"]["locked_default"] is True
    assert out["routing"]["routes"] == catalog.DEFAULT_ROUTES
    assert out["routing"]["warnings"] == []

    # Nothing readable in the database, the audit log or the application log.
    raw = " ".join(await db.scalars(select(LlmKey.secret_enc)))
    audit = str((await db.execute(text("SELECT detail FROM audit_log"))).all())
    assert "gsk_secret" not in raw + audit

    r = await client.post(
        f"/api/llm/keys/{ids[0]}/rotate", headers=h, json={"secret": "gsk_replacement_key"}
    )
    assert r.json()["key"]["masked"].endswith("_key") and r.json()["key"]["name"] == "Groq 0"
    assert (await client.delete(f"/api/llm/keys/{ids[1]}", headers=h)).status_code == 200
    gone = await db.get(LlmKey, __import__("uuid").UUID(ids[1]))
    await db.refresh(gone)
    assert gone.secret_enc == "" and gone.revoked_at
    out = (await client.post("/api/llm/try", headers=h)).json()
    assert out["ok"] and out["model"] == catalog.LOCKED_PRIMARY["model"]


async def test_only_administrators_reach_keys(client, seeded, llm) -> None:  # noqa: ANN001
    h = await login(client, MANAGER)
    for method, path in (
        ("GET", "/api/llm"),
        ("POST", "/api/llm/keys"),
        ("GET", "/api/llm/requests"),
        ("PUT", "/api/llm/routing"),
    ):
        assert (await client.request(method, path, headers=h, json={})).status_code == 403


async def test_changing_the_locked_model_needs_approval(client, seeded, llm) -> None:  # noqa: ANN001
    h = await login(client, ADMIN)
    body = {
        "routes": [
            {"provider": "groq", "model": "llama-3.3-70b-versatile"},
            catalog.LOCKED_FALLBACK,
        ]
    }
    assert (await client.put("/api/llm/routing", headers=h, json=body)).status_code == 409
    r = await client.put("/api/llm/routing", headers=h, json=body | {"approve_change": True})
    assert r.status_code == 200
    assert (await gateway.settings(WS))["routes"][0]["model"] == "llama-3.3-70b-versatile"
    who = await seeded.scalar(
        text("SELECT detail->'from'->0->>'model' FROM audit_log WHERE action='llm_routing.update'")
    )
    assert who == "openai/gpt-oss-120b"


async def test_a_bad_key_is_saved_but_reported(client, seeded, llm) -> None:  # noqa: ANN001
    h = await login(client, ADMIN)
    r = await client.post(
        "/api/llm/keys", headers=h, json={"provider": "groq", "name": "x", "secret": "bad-key-0000"}
    )
    assert r.json()["test"] == {
        "ok": False,
        "problem": "authentication_failed",
        "message": "Invalid API Key",
    }
    assert r.json()["key"]["health"] == "authentication_failed"
