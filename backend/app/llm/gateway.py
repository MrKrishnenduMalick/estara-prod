"""The one door through which ESTARA's backend uses a language model.

For a request it walks the configured routes (provider and model, in order) and, within each,
the workspace's enabled keys by priority:

1. pick the highest-priority key that is healthy and not cooling down;
2. send; on failure, decide from the kind of failure;
3. a brief server or connection fault is retried once on the same key after a jittered wait;
4. a rate limit, spent quota, refused key or timeout moves to the next key;
5. a missing model or unusable answer moves to the next route;
6. an invalid request stops at once: no other key would accept it either;
7. when nothing is left, GatewayError tells the caller to use its own safe path.

There is a cap on attempts and an overall deadline, so it can never loop. Key health lives in
the database (shared by the API and the worker) and is written in its own short transactions,
so it survives a rollback of whatever asked for the answer.

Several keys do not mean several quotas: Groq and OpenAI limit an organisation and Gemini a
project. Keys given the same quota group cool down together."""

from __future__ import annotations

import asyncio
import logging
import random
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from pydantic import BaseModel, ValidationError
from sqlalchemy import or_, select, update
from sqlalchemy.dialects.postgresql import insert

from app import secretbox
from app.db import sessionmaker, workspace_context
from app.llm import adapters, catalog
from app.llm.adapters import Answer, LlmError, Request
from app.models import LlmKey, LlmRequest, Setting

log = logging.getLogger("estara.llm")
BREAKER_AFTER = 3
BREAKER_BASE, BREAKER_MAX = 30, 900
DEFAULTS = {"timeout_seconds": 25, "deadline_seconds": 60, "max_attempts": 6}
transport: httpx.AsyncBaseTransport | None = None  # tests put a fake provider here


class GatewayError(RuntimeError):
    """No provider produced an answer. `kind` says why; the caller must have a safe path."""

    def __init__(self, kind: str, message: str, attempts: list[dict[str, Any]]) -> None:
        super().__init__(message)
        self.kind = kind
        self.attempts = attempts


@dataclass
class Completion:
    answer: Answer
    provider: str
    model: str
    request_id: uuid.UUID
    parsed: Any = None
    repeated: bool = False


@asynccontextmanager
async def _session(ws: uuid.UUID):  # noqa: ANN202
    with workspace_context(ws):
        async with sessionmaker()() as db:
            yield db


async def settings(ws: uuid.UUID) -> dict[str, Any]:
    async with _session(ws) as db:
        row = await db.get(Setting, "llm_routing")
    saved = row.value if row and isinstance(row.value, dict) else {}
    return {"routes": saved.get("routes") or catalog.DEFAULT_ROUTES} | {
        k: saved.get(k) or v for k, v in DEFAULTS.items()
    }


async def _keys(ws: uuid.UUID, provider: str) -> list[LlmKey]:
    now = datetime.now(UTC)
    async with _session(ws) as db:
        return list(
            await db.scalars(
                select(LlmKey)
                .where(
                    LlmKey.provider == provider,
                    LlmKey.enabled.is_(True),
                    LlmKey.revoked_at.is_(None),
                    LlmKey.health != "authentication_failed",
                    or_(LlmKey.cooldown_until.is_(None), LlmKey.cooldown_until <= now),
                )
                .order_by(LlmKey.priority, LlmKey.created_at)
            )
        )


async def _worked(ws: uuid.UUID, key: LlmKey, limits: dict[str, str]) -> None:
    async with _session(ws) as db:
        await db.execute(
            update(LlmKey)
            .where(LlmKey.id == key.id)
            .values(
                health="healthy",
                failures=0,
                cooldown_until=None,
                last_success_at=datetime.now(UTC),
                success_count=LlmKey.success_count + 1,
                **({"limits": limits} if limits else {}),
            )
        )
        await db.commit()


HEALTH = {
    "rate_limited": "rate_limited",
    "quota_exhausted": "quota_exhausted",
    "authentication_failed": "authentication_failed",
    "server_error": "degraded",
    "network": "degraded",
    "timeout": "degraded",
}


async def _failed(ws: uuid.UUID, key: LlmKey, err: LlmError) -> None:
    """Record a failure and decide how long this key (or its quota group) rests."""
    now = datetime.now(UTC)
    values: dict[str, Any] = {
        "last_failure_at": now,
        "failure_count": LlmKey.failure_count + 1,
        "last_error_class": err.kind,
        "last_error": str(err)[:400],
    }
    if err.limits:
        values["limits"] = err.limits
    async with _session(ws) as db:
        row = await db.get(LlmKey, key.id, with_for_update=True)
        if row is None:
            return
        rest: float | None = None
        if err.kind == "rate_limited":
            rest = min(err.wait or 30, 900)
        elif err.kind == "quota_exhausted":
            rest = min(max(err.wait or 3600, 60), 86400)
        elif err.kind in ("server_error", "network", "timeout"):
            row.failures += 1
            if row.failures >= BREAKER_AFTER:  # the breaker opens, longer each time
                rest = min(BREAKER_BASE * 2 ** (row.failures - BREAKER_AFTER), BREAKER_MAX)
        if err.kind in HEALTH:
            values["health"] = (
                "temporarily_unavailable"
                if rest and err.kind in ("server_error", "network", "timeout")
                else HEALTH[err.kind]
            )
        if rest:
            values["cooldown_until"] = now + timedelta(seconds=rest)
        await db.flush()
        await db.execute(update(LlmKey).where(LlmKey.id == key.id).values(**values))
        if rest and row.quota_group and err.kind in ("rate_limited", "quota_exhausted"):
            await db.execute(
                update(LlmKey)
                .where(LlmKey.provider == row.provider, LlmKey.quota_group == row.quota_group)
                .values(health=HEALTH[err.kind], cooldown_until=now + timedelta(seconds=rest))
            )
        await db.commit()


def backoff(attempt: int, wait: float | None = None) -> float:
    """Exponential with full jitter; a Retry-After is honoured exactly, plus a little."""
    if wait is not None:
        return wait + random.uniform(0, 0.25)
    return random.uniform(0.1, min(4.0, 0.5 * 2**attempt))


async def _start(
    ws: uuid.UUID, task: str, idem: str | None
) -> tuple[uuid.UUID, dict[str, Any] | None]:
    """Register the request. With an idempotency key, a finished one returns its answer and
    one still running is refused, so nothing is sent or charged twice."""
    rid, now = uuid.uuid4(), datetime.now(UTC)
    async with _session(ws) as db:
        made = await db.scalar(
            insert(LlmRequest)
            .values(
                id=rid,
                task=task,
                idempotency_key=idem,
                status="running",
                attempts=[],
                created_at=now,
            )
            .on_conflict_do_nothing(index_elements=["workspace_id", "idempotency_key"])
            .returning(LlmRequest.id)
        )
        if made is None:
            row = await db.scalar(
                select(LlmRequest).where(LlmRequest.idempotency_key == idem).with_for_update()
            )
            if row.status == "ok" and row.result:
                return row.id, row.result | {"provider": row.provider, "model": row.model}
            if row.status == "running" and row.created_at > now - timedelta(minutes=3):
                raise GatewayError("in_progress", "The same request is already running", [])
            row.status, row.created_at, rid = "running", now, row.id
        await db.commit()
    return rid, None


async def _finish(ws: uuid.UUID, rid: uuid.UUID, **values: Any) -> None:
    async with _session(ws) as db:
        await db.execute(update(LlmRequest).where(LlmRequest.id == rid).values(**values))
        await db.commit()


async def complete(
    ws: uuid.UUID,
    req: Request,
    *,
    task: str,
    model_type: type[BaseModel] | None = None,
    idempotency_key: str | None = None,
) -> Completion:
    """Get one answer. `model_type` makes the answer structured: it is validated, and an
    answer that does not fit counts as a failure of that route."""
    if model_type is not None:
        req.schema, req.schema_name = strict_schema(model_type), model_type.__name__
    conf = await settings(ws)
    rid, done = await _start(ws, task, idempotency_key)
    if done:
        answer = Answer(done["text"], done.get("tool_calls") or [])
        return Completion(
            answer,
            done["provider"],
            done["model"],
            rid,
            model_type.model_validate_json(answer.text) if model_type else None,
            repeated=True,
        )
    began = time.monotonic()
    deadline = began + float(conf["deadline_seconds"])
    attempts: list[dict[str, Any]] = []
    last = "not_configured"

    async def fail(kind: str, message: str) -> GatewayError:
        await _finish(
            ws,
            rid,
            status="failed",
            attempts=attempts,
            error=f"{kind}: {message}"[:400],
            duration_ms=int((time.monotonic() - began) * 1000),
        )
        return GatewayError(kind, message, attempts)

    for route in conf["routes"]:
        provider = catalog.PROVIDERS.get(route.get("provider", ""))
        if provider is None:
            continue
        gone: set[str] = set()  # models this provider does not have or that answered badly
        spent: set[str] = set()  # quota groups found empty during this request
        for key in await _keys(ws, provider.key):
            model = key.model or route["model"]
            if model in gone or (key.quota_group and key.quota_group in spent):
                continue
            can = catalog.abilities(provider.key, model)
            if (req.needs_tools and not can.tools) or (req.schema and not can.json_mode):
                attempts.append(_trace(provider.key, model, key, "skipped", "unsupported", 0))
                gone.add(model)
                last = "unsupported" if last == "not_configured" else last
                continue
            for again in (0, 1):
                left = deadline - time.monotonic()
                if len(attempts) >= int(conf["max_attempts"]) or left <= 1:
                    raise await fail(last, "The attempt limit or deadline was reached")
                t0 = time.monotonic()
                try:
                    secret = secretbox.open_(key.secret_enc, ws, "llm-key")
                    answer = await adapters.send(
                        provider.key,
                        provider.style,
                        (key.base_url or provider.base_url).rstrip("/"),
                        secret,
                        model,
                        req,
                        timeout=min(float(conf["timeout_seconds"]), left),
                        transport=transport,
                    )
                    parsed = None
                    if model_type is not None:
                        try:
                            parsed = model_type.model_validate_json(_json_only(answer.text))
                        except ValidationError:
                            raise LlmError(
                                "bad_output", "The answer did not fit the requested form"
                            ) from None
                except secretbox.SecretError as exc:
                    err = LlmError("authentication_failed", str(exc))
                except LlmError as exc:
                    err = exc
                else:
                    ms = int((time.monotonic() - t0) * 1000)
                    attempts.append(_trace(provider.key, model, key, "ok", None, ms))
                    await _worked(ws, key, answer.limits)
                    await _finish(
                        ws,
                        rid,
                        status="ok",
                        provider=provider.key,
                        model=model,
                        key_id=key.id,
                        attempts=attempts,
                        input_tokens=answer.input_tokens,
                        output_tokens=answer.output_tokens,
                        duration_ms=int((time.monotonic() - began) * 1000),
                        result={
                            "text": _json_only(answer.text) if model_type else answer.text,
                            "tool_calls": answer.tool_calls,
                        }
                        if idempotency_key
                        else None,
                    )
                    return Completion(answer, provider.key, model, rid, parsed)
                ms = int((time.monotonic() - t0) * 1000)
                attempts.append(_trace(provider.key, model, key, "failed", err.kind, ms, str(err)))
                last = err.kind
                log.warning(
                    "llm %s: %s/%s key %s failed: %s", task, provider.key, model, key.id, err.kind
                )
                if err.kind == "invalid_request":
                    raise await fail("invalid_request", str(err))
                await _failed(ws, key, err)
                if err.kind in ("rate_limited", "quota_exhausted") and key.quota_group:
                    spent.add(key.quota_group)
                if err.kind in adapters.NEXT_ROUTE:
                    gone.add(model)
                    break
                short_limit = err.kind == "rate_limited" and err.wait is not None and err.wait <= 2
                if again == 0 and (err.kind in adapters.RETRY_SAME or short_limit):
                    await asyncio.sleep(backoff(again, err.wait if short_limit else None))
                    continue
                break
    if not attempts:
        raise await fail(last, "No usable language-model key: add or test one in API keys")
    raise await fail(last, "Every configured provider failed")


def _trace(
    provider: str, model: str, key: LlmKey, result: str, kind: str | None, ms: int, note: str = ""
) -> dict[str, Any]:
    return {
        "provider": provider,
        "model": model,
        "key": key.name,
        "key_id": str(key.id),
        "result": result,
        "class": kind,
        "ms": ms,
        **({"note": note[:200]} if note else {}),
    }


def _json_only(text: str) -> str:
    """Some models wrap JSON in a code fence."""
    t = text.strip()
    if t.startswith("```"):
        t = t.strip("`").removeprefix("json").strip()
    a, b = t.find("{"), t.rfind("}")
    return t[a : b + 1] if a >= 0 and b > a else t


def strict_schema(model_type: type[BaseModel]) -> dict[str, Any]:
    """The JSON Schema in the strict form providers ask for: every property required, nothing
    extra allowed."""

    def walk(node: Any) -> Any:
        if isinstance(node, list):
            return [walk(x) for x in node]
        if not isinstance(node, dict):
            return node
        out = {
            # `properties` maps field names, one of which may be "title": keep them all
            k: {name: walk(x) for name, x in v.items()} if k == "properties" else walk(v)
            for k, v in node.items()
            if k not in ("default", "title", "maxLength", "maxItems")
        }
        if out.get("type") == "object" and "properties" in out:
            out["required"] = list(out["properties"])
            out["additionalProperties"] = False
        return out

    return walk(model_type.model_json_schema())


# ---------------------------------------------------------------- key tests


async def test_key(ws: uuid.UUID, key: LlmKey) -> dict[str, Any]:
    """Check a key by listing models (no tokens are spent) and that its route's model exists."""
    provider = catalog.PROVIDERS[key.provider]
    conf = await settings(ws)
    try:
        secret = secretbox.open_(key.secret_enc, ws, "llm-key")
        names, ms, limits = await adapters.models(
            provider.style,
            (key.base_url or provider.base_url).rstrip("/"),
            secret,
            transport,
        )
    except (LlmError, secretbox.SecretError) as exc:
        err = exc if isinstance(exc, LlmError) else LlmError("authentication_failed", str(exc))
        await _failed(ws, key, err)
        return {"ok": False, "problem": err.kind, "message": str(err)}
    await _worked(ws, key, limits)
    wanted = (
        [key.model]
        if key.model
        else [r["model"] for r in conf["routes"] if r["provider"] == key.provider]
    )
    missing = [m for m in wanted if m not in names]
    return {
        "ok": True,
        "latency_ms": ms,
        "models": names[:300],
        "missing_models": missing,
        "message": "The key works"
        + (f", but this account cannot use {', '.join(missing)}" if missing else ""),
    }
