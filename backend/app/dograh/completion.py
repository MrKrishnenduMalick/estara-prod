"""What happens when Dograh reports a finished call: fetch the transcript, check what was
said, store or refuse the recording, settle transfers and build the call's intelligence.

Each step can be repeated safely, because Dograh and the worker may both retry."""

from __future__ import annotations

import logging
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.dograh.client import MAX_AUDIO, MAX_TRANSCRIPT, Dograh, DograhError
from app.models import Call, TranscriptSegment, WebhookInbox
from app.providers import store
from app.recordings import service as recordings
from app.voice import runtime

log = logging.getLogger("estara.completion")
MAX_ATTEMPTS = 6
BACKOFF = [30, 120, 600, 1800, 7200]
_LINE = re.compile(
    r"^\s*(?:\[(?P<at>[^\]]*)\]\s*)?(?P<who>user|assistant|caller|customer|agent|bot)\s*:\s*"
    r"(?P<text>.*)$",
    re.I,
)
CUSTOMER = {"user", "caller", "customer"}


def _when(raw: str | None) -> datetime | None:
    if not raw:
        return None
    first = raw.split("->")[0].strip()
    try:
        at = datetime.fromisoformat(first.replace("Z", "+00:00"))
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def parse_transcript(text: str) -> list[dict[str, Any]]:
    """Dograh's transcript file: '[time] user: ...' and '[time] assistant: ...', one per line.
    A line without a speaker continues the one before it."""
    out: list[dict[str, Any]] = []
    start: datetime | None = None
    for line in text.splitlines():
        m = _LINE.match(line)
        if not m:
            if line.strip() and out:
                out[-1]["text"] += " " + line.strip()
            continue
        at = _when(m["at"])
        start = start or at
        if not m["text"].strip():
            continue
        out.append(
            {
                "speaker": "customer" if m["who"].lower() in CUSTOMER else "agent",
                "text": m["text"].strip(),
                "at_seconds": round((at - start).total_seconds(), 1) if at and start else None,
            }
        )
    return out


def as_text(segments: list[dict[str, Any]]) -> str:
    return "\n".join(
        f"{'Customer' if s['speaker'] == 'customer' else 'Agent'}: {s['text']}" for s in segments
    )


async def save_transcript(db: AsyncSession, call: Call, segments: list[dict[str, Any]]) -> None:
    await db.execute(delete(TranscriptSegment).where(TranscriptSegment.call_id == call.id))
    for i, s in enumerate(segments):
        db.add(TranscriptSegment(call_id=call.id, position=i, **s))
    call.transcript = as_text(segments)
    call.transcript_status = "available" if segments else "empty"
    await db.flush()


async def client(db: AsyncSession) -> Dograh | None:
    c = await store.load(db, "dograh")
    if not c or not c.get("base_url") or not c.get("api_key"):
        return None
    return Dograh(c["base_url"], c["api_key"])


def _num(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


async def process(db: AsyncSession, payload: dict[str, Any], api: Dograh | None) -> Call:
    from app.dograh.gateway import call_for
    from app.intel import build

    def text(key: str, limit: int = 120) -> str | None:
        v = payload.get(key)
        return str(v)[:limit] if v not in (None, "", "None", "null") else None

    call, _new = await call_for(
        db,
        str(payload["call_id"])[:120],
        caller=text("caller_number", 32),
        called=text("called_number", 32),
        agent_id=text("workflow_id", 64),
    )
    call.status = "ended"
    call.ended_reason = text("call_status", 80) or text("disposition", 80)
    started = _when(text("call_time"))
    if started:
        call.started_at = started
    duration = _num(payload.get("duration"))
    transcript_url, recording_url = text("transcript_url", 2000), text("recording_url", 2000)
    if api and call.workflow_id and not (transcript_url and duration is not None):
        try:  # the webhook's links are optional; the run record has them too
            run = await api.run(call.workflow_id, call.external_call_id)
            transcript_url = transcript_url or run.get("transcript_public_url")
            recording_url = recording_url or run.get("recording_public_url")
            if duration is None:
                duration = _num((run.get("cost_info") or {}).get("call_duration_seconds"))
        except (DograhError, ValueError) as exc:
            log.warning("could not read run %s: %s", call.external_call_id, exc)
    if duration is not None:
        call.duration_seconds = max(0, int(duration))
    call.ended_at = (
        call.started_at + timedelta(seconds=call.duration_seconds)
        if call.duration_seconds is not None
        else datetime.now(UTC)
    )
    if call.transcript_status != "available":
        if transcript_url and api:
            raw, _type = await api.artifact(transcript_url, MAX_TRANSCRIPT)
            await save_transcript(db, call, parse_transcript(raw.decode("utf-8", "replace")))
        else:
            call.transcript_status = "not_supplied"
    if not call.duration_seconds and call.transcript_status != "available":
        call.status = "missed"  # it rang, but nobody and nothing spoke
    await _recording(db, call, api, recording_url)
    if call.transcript_status == "available":
        await runtime.audit_call(db, call)
    await runtime.settle_transfers(db, call, call.ended_reason or "")
    await build.for_call(db, call)  # rescores the lead, so the summary comes second
    await runtime.write_summary(db, call)
    return call


async def _recording(db: AsyncSession, call: Call, api: Dograh | None, url: str | None) -> None:
    r = await recordings.row_for(db, call)
    if r.status in ("available", "deleted"):
        return
    consent, _s, _w = await recordings.may_keep(db, call)
    data = ctype = None
    if consent and url and api:  # never download audio that may not be kept
        data, ctype = await api.artifact(url, MAX_AUDIO)
    await recordings.ingest(db, call, data, ctype)


async def attempt(db: AsyncSession, inbox_id: uuid.UUID, api: Dograh | None = None) -> str:
    row = await db.scalar(
        select(WebhookInbox)
        .where(WebhookInbox.id == inbox_id, WebhookInbox.status != "done")
        .with_for_update(skip_locked=True)
    )
    if row is None:
        return "skipped"
    row.attempts += 1
    tries, payload = row.attempts, dict(row.payload)
    try:
        async with db.begin_nested():
            await process(db, payload, api or await client(db))
        row.status, row.processed_at, row.error, row.next_try_at = (
            "done",
            datetime.now(UTC),
            None,
            None,
        )
        # The links are bearer secrets: they are not needed once the files are here.
        row.payload = {k: v for k, v in payload.items() if not k.endswith("_url")}
        out = "done"
    except Exception as exc:
        log.exception("call completion failed (attempt %s)", tries)
        final = tries >= MAX_ATTEMPTS or (isinstance(exc, DograhError) and not exc.retry)
        row.error = str(exc)[:400] or type(exc).__name__
        row.status = "failed" if final else "received"
        row.next_try_at = (
            None
            if final
            else datetime.now(UTC) + timedelta(seconds=BACKOFF[min(tries, len(BACKOFF)) - 1])
        )
        out = row.status
        if final:
            from app.notify import notify

            await notify(
                db,
                "integration",
                "A finished call could not be processed",
                f"Call {payload.get('call_id')}: {row.error}. Open Integrations > Dograh.",
            )
    await db.commit()
    return out


async def close_abandoned(db: AsyncSession, minutes: int = 45) -> int:
    """Calls whose completion webhook never came. They are closed as what we know, and the
    team can see that no transcript arrived."""
    n = 0
    for call in list(
        await db.scalars(
            select(Call).where(
                Call.status == "in_progress",
                Call.provider == "dograh",
                Call.started_at < datetime.now(UTC) - timedelta(minutes=minutes),
            )
        )
    ):
        call.status, call.ended_reason = "ended", "no completion report from Dograh"
        call.ended_at = datetime.now(UTC)
        if call.transcript_status == "none":
            call.transcript_status = "not_supplied"
        from app.intel import build

        await build.for_call(db, call)
        await runtime.write_summary(db, call)
        n += 1
    if n:
        await db.commit()
    return n
