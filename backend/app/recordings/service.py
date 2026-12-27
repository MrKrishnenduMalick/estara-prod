"""Call recordings: off unless switched on, kept only with the caller's recorded consent, in
private storage, for at most 90 days.

The status always says what is true: not_enabled, consent_missing, pending, not_supplied (the
voice platform had no audio), available, failed or deleted."""

from __future__ import annotations

import hashlib
import logging
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import workspace
from app.audit import record
from app.dograh import policy
from app.models import Call, CallRecording, Consent
from app.recordings import storage
from app.settings import get_settings

log = logging.getLogger("estara.recordings")
MAX_BYTES = 200_000_000
TYPES = {
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/wave": "wav",
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/ogg": "ogg",
    "audio/webm": "webm",
    "audio/mp4": "m4a",
}


def kind_of(data: bytes, claimed: str | None) -> str | None:
    """The audio type from the file's own first bytes: a claimed type is not trusted."""
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "audio/wav"
    if data[:3] == b"ID3" or data[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return "audio/mpeg"
    if data[:4] == b"OggS":
        return "audio/ogg"
    if data[:4] == b"\x1a\x45\xdf\xa3":
        return "audio/webm"
    if data[4:8] == b"ftyp":
        return "audio/mp4"
    return None


def retention_days() -> int:
    limit = get_settings().recording_retention_days
    chosen = workspace.setting("recording_retention_days")
    return min(limit, int(chosen)) if chosen else limit


async def row_for(db: AsyncSession, call: Call) -> CallRecording:
    r = await db.scalar(select(CallRecording).where(CallRecording.call_id == call.id))
    if r is None:
        r = CallRecording(call_id=call.id, lead_id=call.lead_id, status="not_enabled")
        db.add(r)
        await db.flush()
    return r


async def may_keep(db: AsyncSession, call: Call) -> tuple[Consent | None, str, str]:
    """(consent, status, reason). Checked before any audio is downloaded."""
    if not policy.rules()["recording_enabled"]:
        return None, "not_enabled", "Recording is switched off for this workspace"
    consent = await db.scalar(
        select(Consent)
        .where(Consent.call_id == call.id, Consent.kind == "recording")
        .order_by(Consent.created_at.desc())
        .limit(1)
    )
    if consent is None:
        return None, "consent_missing", "The caller was not recorded as agreeing"
    if consent.status != "granted":
        return None, "consent_missing", "The caller declined recording"
    return consent, "pending", ""


async def ingest(
    db: AsyncSession, call: Call, data: bytes | None, content_type: str | None, reason: str = ""
) -> CallRecording:
    """Store audio already fetched from the voice platform (None: it supplied none)."""
    r = await row_for(db, call)
    if r.status in ("available", "deleted"):
        return r
    r.lead_id = call.lead_id
    consent, status, why = await may_keep(db, call)
    if consent is None:
        r.status, r.detail = status, why
        return r
    if not data:
        r.status = "not_supplied"
        r.detail = reason or "The voice platform supplied no recording for this call"
        return r
    ctype = kind_of(data, content_type)
    if ctype is None or len(data) > MAX_BYTES:
        r.status, r.detail = "failed", "The file received was not a usable audio recording"
        return r
    key = f"{workspace.profile().id}/{call.id}/{uuid.uuid4().hex}.{TYPES[ctype]}"
    try:
        await storage.put(key, data, ctype)
    except (storage.StorageError, OSError) as exc:
        r.status, r.detail = "failed", str(exc)[:300]
        return r
    r.status, r.detail, r.storage_key, r.content_type = "available", None, key, ctype
    r.consent_id, r.bytes = consent.id, len(data)
    r.sha256 = hashlib.sha256(data).hexdigest()
    r.duration_seconds, r.started_at = call.duration_seconds, call.started_at
    r.expires_at = r.created_at + timedelta(days=retention_days())
    await db.flush()
    return r


async def erase(db: AsyncSession, r: CallRecording, *, reason: str, actor: object = None) -> None:
    """Delete the audio first; the row stays to show that it existed and when it went."""
    if r.storage_key:
        await storage.delete(r.storage_key)
    r.status, r.detail, r.deleted_at = "deleted", reason[:300], datetime.now(UTC)
    r.storage_key = None
    await record(
        db,
        actor,  # type: ignore[arg-type]
        "recording.delete",
        entity="call",
        entity_id=r.call_id,
        detail={"reason": reason},
    )


async def expire(db: AsyncSession) -> int:
    n = 0
    for r in list(
        await db.scalars(
            select(CallRecording).where(
                CallRecording.storage_key.is_not(None),
                CallRecording.expires_at <= datetime.now(UTC),
            )
        )
    ):
        try:
            await erase(db, r, reason="retention period ended")
            await db.commit()
            n += 1
        except (storage.StorageError, OSError):
            await db.rollback()
            log.exception("could not delete an expired recording")
    return n
