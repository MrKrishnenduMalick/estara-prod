"""The HTTP side of the Dograh contract. Every route authenticates with the workspace's own
token; the workspace comes from the token and from nothing else.

POST /api/dograh/tools/{name}      the eight tools (Dograh HTTP API tools)
POST /api/dograh/pre-call          Dograh's Pre-Call Data Fetch: contact and call record are
                                   created here, before the agent speaks
POST /api/dograh/call-completed    Dograh's Webhook node, once per finished call"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app import tokens, workspace
from app.db import get_db, sessionmaker, workspace_context
from app.dograh import completion, contract, policy
from app.dograh.handlers import HANDLERS, NotYours
from app.models import ApiToken, Call, ToolCall, WebhookInbox
from app.settings import get_settings
from app.voice import runtime
from app.voice.tools import ToolContext

log = logging.getLogger("estara.dograh")
router = APIRouter(prefix="/api/dograh", tags=["dograh"])
Db = Annotated[AsyncSession, Depends(get_db)]
Token = Annotated[ApiToken, Depends(tokens.provider("dograh"))]
MAX_BODY = 64_000
SAFE = {
    "status": "error",
    "say": "I'm having trouble looking that up right now. I'll have the team confirm it for you.",
    "rule": "Do not guess the answer.",
}


async def _body(request: Request) -> dict[str, Any]:
    raw = await request.body()
    if len(raw) > MAX_BODY:
        raise HTTPException(413, "Request too large")
    try:
        data = json.loads(raw or b"{}")
    except ValueError:
        raise HTTPException(400, "Body must be JSON") from None
    if not isinstance(data, dict):
        raise HTTPException(400, "Body must be a JSON object")
    return data


def _text(v: Any, limit: int) -> str | None:
    return str(v).strip()[:limit] or None if v not in (None, "", "null") else None


async def call_for(
    db: AsyncSession,
    run_id: str,
    *,
    caller: str | None = None,
    called: str | None = None,
    agent_id: str | None = None,
) -> tuple[Call, bool]:
    """One call record per Dograh run, however many requests race to create it."""
    made = await db.scalar(
        insert(Call)
        .values(
            id=uuid.uuid4(),
            provider="dograh",
            external_call_id=run_id,
            direction="inbound",
            channel="phone" if caller else "web",
            status="in_progress",
            caller_number=caller,
            called_number=called,
            workflow_id=agent_id,
            started_at=datetime.now(UTC),
            data_source="demo" if workspace.is_demo() else "client",
            sim_state={},
            state={},
            recording_consent="not_requested",
            transcript_status="none",
        )
        .on_conflict_do_nothing(index_elements=["workspace_id", "provider", "external_call_id"])
        .returning(Call.id)
    )
    call = await db.scalar(
        select(Call).where(Call.provider == "dograh", Call.external_call_id == run_id)
    )
    if caller and not call.caller_number:
        call.caller_number, call.channel = caller, "phone"
    return call, made is not None


# ---------------------------------------------------------------- tools


def _key(run_id: str, name: str, args: dict[str, Any], header: str | None) -> tuple[str, bool]:
    """Dograh sends no id for a tool call, so a repeated write is recognised by its run, tool
    and arguments (or an Idempotency-Key header when one is sent)."""
    if header:
        return f"key:{hashlib.sha256(f'{name}:{header}'.encode()).hexdigest()[:48]}", True
    canon = json.dumps(args, sort_keys=True, default=str, ensure_ascii=False)
    return f"args:{hashlib.sha256(f'{run_id}:{name}:{canon}'.encode()).hexdigest()[:48]}", False


# A profile may legitimately return to an earlier value ("no, 2 million after all"), so the
# same arguments count as a repeat only for a short while. The other writes never repeat.
REPEAT_WINDOW = {"create_or_update_lead": timedelta(seconds=20)}


async def _stored(db: AsyncSession, run_id: str, key: str, name: str, sent: bool) -> Any:
    row = await db.scalar(
        select(ToolCall)
        .where(ToolCall.external_call_id == run_id, ToolCall.tool_call_id.like(key + "%"))
        .order_by(ToolCall.created_at.desc())
        .limit(1)
    )
    if row is None or not row.ok:
        return None
    window = REPEAT_WINDOW.get(name)
    if window and not sent and row.created_at < datetime.now(UTC) - window:
        return None
    return row.result


@router.post("/tools/{name}")
async def run_tool(name: str, request: Request, db: Db, _: Token) -> JSONResponse:
    if name not in contract.TOOLS:
        raise HTTPException(404, "Unknown tool")
    body = await _body(request)
    run_id = _text(body.pop("call_id", None), 120)
    if not run_id:
        raise HTTPException(422, "call_id is required (a preset parameter in Dograh)")
    caller, agent_id = _text(body.pop("caller_number", None), 32), body.pop("agent_id", None)
    started = time.perf_counter()
    try:
        args = contract.TOOLS[name][0].model_validate(body)
    except ValidationError as exc:
        problems = [
            f"{'.'.join(str(x) for x in e['loc']) or 'body'}: {e['msg']}" for e in exc.errors()[:6]
        ]
        return JSONResponse(
            {
                "status": "invalid",
                "problems": problems,
                "message": "Fix these values and call the tool again, or ask the caller.",
            },
            422,
        )
    call, _new = await call_for(db, run_id, caller=caller, agent_id=_text(agent_id, 64))
    if runtime.too_many(run_id):
        await db.commit()
        return JSONResponse(
            SAFE | {"message": "Too many lookups on this call. Pause, then offer a callback."}, 429
        )
    clean = args.model_dump(exclude_none=True, mode="json")
    key, sent = _key(run_id, name, clean, request.headers.get("idempotency-key"))
    write = name in contract.WRITES
    if write:
        # One write at a time per call, so a simultaneous repeat waits and finds the answer.
        await db.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"call:{call.id}"}
        )
        done = await _stored(db, run_id, key, name, sent)
        if done is not None:
            await db.commit()
            return JSONResponse(done | {"repeated": True})
    call_pk, code = call.id, 200
    try:
        async with asyncio.timeout(get_settings().tool_timeout_seconds):
            async with db.begin_nested():
                result = await HANDLERS[name](ToolContext(db, call), args)
        ok = True
    except NotYours:
        result, ok, code = (
            {"status": "refused", "message": "That lead does not belong to this caller."},
            False,
            403,
        )
    except TimeoutError:
        await db.rollback()
        log.warning("tool %s timed out on call %s", name, run_id)
        result, ok, code = SAFE | {"reason": "timeout"}, False, 504
    except Exception:
        await db.rollback()
        log.exception("tool %s failed on call %s", name, run_id)
        result, ok, code = dict(SAFE), False, 500
    call = await db.get(Call, call_pk) or (await call_for(db, run_id, caller=caller))[0]
    result = runtime._jsonable(result) | policy.time_check(call)
    db.add(
        ToolCall(
            external_call_id=run_id,
            tool_call_id=f"{key}:{uuid.uuid4().hex[:12]}",
            tool_name=name,
            arguments=clean,
            result=result,
            ok=ok,
            duration_ms=int((time.perf_counter() - started) * 1000),
        )
    )
    await db.commit()
    return JSONResponse(result, code)


# ---------------------------------------------------------------- before the agent speaks


@router.post("/pre-call")
async def pre_call(request: Request, db: Db, _: Token) -> dict[str, Any]:
    body = await _body(request)
    data = body.get("call_inbound") if isinstance(body.get("call_inbound"), dict) else body
    run_id = _text(data.get("workflow_run_id"), 120)
    if not run_id:
        raise HTTPException(422, "workflow_run_id is required")
    call, new = await call_for(
        db,
        run_id,
        caller=_text(data.get("from_number"), 32),
        called=_text(data.get("to_number"), 32),
        agent_id=_text(data.get("agent_id"), 64),
    )
    if new:
        await ToolContext(db, call, "system").lead()  # contact and lead exist before "hello"
    call.disclosure_given_at = call.disclosure_given_at or datetime.now(UTC)
    context = await policy.opening(db, call)
    await db.commit()
    return {"call_inbound": {"initial_context": context}}


# ---------------------------------------------------------------- after the call


@router.post("/call-completed")
async def call_completed(
    request: Request, db: Db, _: Token, background: BackgroundTasks
) -> dict[str, Any]:
    """Store the delivery and answer at once; the work happens after the reply, and the worker
    retries it if it fails. A repeated delivery is counted, not applied again."""
    body = await _body(request)
    run_id = _text(body.get("call_id"), 120)
    if not run_id:
        raise HTTPException(422, "call_id is required")
    key = f"completed:{run_id}"
    made = await db.scalar(
        insert(WebhookInbox)
        .values(
            id=uuid.uuid4(),
            provider="dograh",
            event_key=key,
            status="received",
            payload=body,
            attempts=0,
            deliveries=1,
            next_try_at=datetime.now(UTC) + timedelta(minutes=2),
            received_at=datetime.now(UTC),
        )
        .on_conflict_do_nothing(index_elements=["workspace_id", "provider", "event_key"])
        .returning(WebhookInbox.id)
    )
    if made is None:
        row = await db.scalar(select(WebhookInbox).where(WebhookInbox.event_key == key))
        row.deliveries += 1
        await db.commit()
        return {"ok": True, "duplicate": True}
    ws = workspace.profile().id
    await db.commit()
    background.add_task(process_now, ws, made)
    return {"ok": True, "duplicate": False}


async def process_now(workspace_id: uuid.UUID, inbox_id: uuid.UUID) -> None:
    with workspace_context(workspace_id):
        async with sessionmaker()() as db:
            await workspace.use(db, workspace_id)
            await completion.attempt(db, inbox_id)
