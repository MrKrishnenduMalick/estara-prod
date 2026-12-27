"""The background worker: one small loop, safe to run more than once at a time.

    python -m app.worker            keep running
    python -m app.worker --once     one round (for a scheduler)

Each round, for every active workspace on its own: retry call reports that failed, close calls
that never reported, send due follow-ups, turn silence into a task for a person, and apply the
retention limits. A problem in one workspace never stops the others."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import signal
import sys
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select, text, update

from app import dbguard, logs, workspace
from app.db import get_engine, sessionmaker, workspace_context
from app.dograh import completion
from app.followups import service as followups
from app.models import Call, LlmRequest, ToolCall, TranscriptSegment, WebhookInbox
from app.recordings import service as recordings
from app.settings import get_settings

log = logging.getLogger("estara.worker")


async def retry_reports(db: Any) -> int:
    ids = list(
        await db.scalars(
            select(WebhookInbox.id)
            .where(
                WebhookInbox.provider == "dograh",
                WebhookInbox.status == "received",
                WebhookInbox.next_try_at <= datetime.now(UTC),
            )
            .order_by(WebhookInbox.received_at)
            .limit(20)
        )
    )
    await db.commit()
    for i in ids:
        await completion.attempt(db, i)
    return len(ids)


async def send_messages(db: Any) -> dict[str, int]:
    out: dict[str, int] = {}
    ids = await followups.due(db)
    await db.commit()
    for i in ids:
        r = await followups.send(db, i)
        out[r] = out.get(r, 0) + 1
    return out


async def retention(db: Any) -> dict[str, int]:
    """Transcripts after 12 months, audit entries after 24, recordings by their own date."""
    s, now = get_settings(), datetime.now(UTC)
    old = now - timedelta(days=s.transcript_retention_days)
    stale = select(Call.id).where(Call.started_at < old)
    refs = select(Call.external_call_id).where(Call.started_at < old)
    segments = (
        await db.execute(delete(TranscriptSegment).where(TranscriptSegment.call_id.in_(stale)))
    ).rowcount
    calls = (
        await db.execute(
            update(Call)
            .where(Call.started_at < old, Call.transcript.is_not(None))
            .values(transcript=None, transcript_status="expired")
            .execution_options(synchronize_session=False)
        )
    ).rowcount
    # What the caller said also appears in tool arguments and in the structured record.
    await db.execute(
        update(ToolCall)
        .where(ToolCall.external_call_id.in_(refs))
        .values(arguments={}, result={})
        .execution_options(synchronize_session=False)
    )
    await db.execute(
        text(
            "UPDATE call_intelligence SET data = data - 'conversation' - 'unsupported_claims' "
            "WHERE data ? 'conversation' AND call_id IN "
            "(SELECT id FROM calls WHERE started_at < :old)"
        ),
        {"old": old},
    )
    await db.execute(delete(LlmRequest).where(LlmRequest.created_at < now - timedelta(days=90)))
    await db.execute(
        update(LlmRequest)
        .where(LlmRequest.created_at < now - timedelta(days=2), LlmRequest.result.is_not(None))
        .values(result=None)
        .execution_options(synchronize_session=False)
    )
    await db.execute(
        delete(WebhookInbox).where(
            WebhookInbox.status == "done", WebhookInbox.received_at < now - timedelta(days=30)
        )
    )
    audit = await db.scalar(select(func.estara_sys.purge_audit(s.audit_retention_days)))
    await db.commit()
    return {
        "transcripts": calls or segments,
        "audit": audit or 0,
        "recordings": await recordings.expire(db),
    }


async def one_workspace(ws: uuid.UUID) -> dict[str, Any]:
    out: dict[str, Any] = {}
    jobs = (
        ("reports", retry_reports),
        ("abandoned", completion.close_abandoned),
        ("messages", send_messages),
        ("silence", followups.recover_and_close),
        ("retention", retention),
    )
    with workspace_context(ws):
        for name, job in jobs:
            async with sessionmaker()() as db:
                await workspace.use(db, ws)
                try:
                    out[name] = await job(db)
                except Exception:
                    await db.rollback()
                    log.exception("worker job %s failed in workspace %s", name, ws)
                    out[name] = "failed"
    return out


async def round_() -> dict[str, Any]:
    # One worker does a round at a time; a second one skips. The lock belongs to its connection,
    # so this one connection is held for the whole round.
    async with get_engine().connect() as lock:
        if not await lock.scalar(text("SELECT pg_try_advisory_lock(814202612)")):
            return {"skipped": "another worker is running"}
        await lock.commit()
        try:
            async with sessionmaker()() as db:
                ids = await workspace.active_ids(db)
            return {str(ws): await one_workspace(ws) for ws in ids}
        finally:
            await lock.execute(text("SELECT pg_advisory_unlock(814202612)"))
            await lock.commit()


async def main(once: bool) -> int:
    logs.configure()
    async with sessionmaker()() as db:
        issues = get_settings().problems() + await dbguard.problems(db)
    if issues and get_settings().environment == "production":
        log.error("refusing to start: %s", "; ".join(issues))
        return 1
    if once:
        print(await round_())
        return 0
    stop = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(NotImplementedError):  # Windows
            asyncio.get_running_loop().add_signal_handler(sig, stop.set)
    while not stop.is_set():
        try:
            await round_()
        except Exception:
            log.exception("worker round failed")
        try:
            await asyncio.wait_for(stop.wait(), get_settings().worker_interval_seconds)
        except TimeoutError:
            continue
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main("--once" in sys.argv)))
