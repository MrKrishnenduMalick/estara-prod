"""Webhooks from message providers. Each request is proved by the provider's own signature,
made with the client's own secret, before anything in it is read.

The address names the workspace (/api/webhooks/whatsapp/{slug}); the signature decides."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse, Response
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app import workspace
from app.db import get_db
from app.followups import service as followups
from app.models import OutboundMessage, WebhookInbox
from app.providers import store
from app.settings import get_settings

router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])
Db = Annotated[AsyncSession, Depends(get_db)]
MAX_BODY = 512_000


async def _config(db: AsyncSession, slug: str, provider: str) -> dict[str, Any]:
    ws = await workspace.resolve_slug(db, slug)
    if ws is None:
        raise HTTPException(404, "Not found")
    await workspace.use(db, ws)
    c = await store.load(db, provider)
    if c is None:
        raise HTTPException(404, "Not found")
    return c


async def _once(db: AsyncSession, provider: str, key: str) -> bool:
    """True the first time an event is seen."""
    made = await db.scalar(
        insert(WebhookInbox)
        .values(
            id=uuid.uuid4(),
            provider=provider,
            event_key=key[:200],
            status="done",
            payload={},
            attempts=1,
            deliveries=1,
            received_at=datetime.now(UTC),
            processed_at=datetime.now(UTC),
        )
        .on_conflict_do_nothing(index_elements=["workspace_id", "provider", "event_key"])
        .returning(WebhookInbox.id)
    )
    return made is not None


async def _delivery(db: AsyncSession, ref: str, status: str, error: str | None = None) -> None:
    m = await db.scalar(select(OutboundMessage).where(OutboundMessage.provider_message_id == ref))
    if m is None or m.status not in ("sent", "delivered"):
        return
    if status in ("delivered", "read"):
        m.status = "delivered"
    elif status in ("failed", "undelivered"):
        m.status, m.error = "failed", (error or "The provider could not deliver it")[:400]


# ---------------------------------------------------------------- WhatsApp (Meta)


def verify_token(app_secret: str) -> str:
    """What to enter as Meta's verify token: derived, so there is nothing more to store."""
    return hmac.new(app_secret.encode(), b"estara-verify", hashlib.sha256).hexdigest()[:32]


@router.get("/whatsapp/{slug}")
async def whatsapp_verify(slug: str, request: Request, db: Db) -> Response:
    c = await _config(db, slug, "whatsapp")
    q = request.query_params
    if q.get("hub.mode") == "subscribe" and hmac.compare_digest(
        q.get("hub.verify_token", ""), verify_token(c["app_secret"])
    ):
        return PlainTextResponse(q.get("hub.challenge", "")[:200])
    raise HTTPException(403, "Verification failed")


@router.post("/whatsapp/{slug}")
async def whatsapp(slug: str, request: Request, db: Db) -> dict[str, bool]:
    c = await _config(db, slug, "whatsapp")
    raw = await request.body()
    if len(raw) > MAX_BODY:
        raise HTTPException(413, "Too large")
    expected = "sha256=" + hmac.new(c["app_secret"].encode(), raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(request.headers.get("x-hub-signature-256", ""), expected):
        raise HTTPException(401, "Bad signature")
    try:
        body = json.loads(raw)
    except ValueError:
        raise HTTPException(400, "Body must be JSON") from None
    for entry in body.get("entry") or []:
        for change in entry.get("changes") or []:
            v = change.get("value") or {}
            for s in v.get("statuses") or []:
                if await _once(db, "whatsapp", f"{s.get('id')}:{s.get('status')}"):
                    err = ((s.get("errors") or [{}])[0]).get("title")
                    await _delivery(db, str(s.get("id")), str(s.get("status")), err)
            for m in v.get("messages") or []:
                if await _once(db, "whatsapp", str(m.get("id"))):
                    text = (
                        (m.get("text") or {}).get("body")
                        or (m.get("button") or {}).get("text")
                        or ((m.get("interactive") or {}).get("button_reply") or {}).get("title")
                        or f"[{m.get('type', 'message')}]"
                    )
                    await followups.inbound(db, "whatsapp", str(m.get("from") or ""), text)
    await db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- SMS (Twilio)


def twilio_signature(auth_token: str, url: str, params: dict[str, str]) -> str:
    text = url + "".join(k + params[k] for k in sorted(params))
    return base64.b64encode(
        hmac.new(auth_token.encode(), text.encode(), hashlib.sha1).digest()
    ).decode()


@router.post("/twilio/{slug}")
async def twilio(slug: str, request: Request, db: Db) -> Response:
    c = await _config(db, slug, "twilio")
    form = {k: str(v) for k, v in (await request.form()).items()}
    # Twilio signs the public address it called, which a proxy may hide from this server.
    base = get_settings().public_base_url or str(request.base_url).rstrip("/")
    url = base + request.url.path + (f"?{request.url.query}" if request.url.query else "")
    if not hmac.compare_digest(
        request.headers.get("x-twilio-signature", ""), twilio_signature(c["auth_token"], url, form)
    ):
        raise HTTPException(401, "Bad signature")
    sid = form.get("MessageSid", "")
    if form.get("MessageStatus"):
        if await _once(db, "twilio", f"{sid}:{form['MessageStatus']}"):
            await _delivery(db, sid, form["MessageStatus"], form.get("ErrorCode"))
    elif form.get("Body") is not None and await _once(db, "twilio", sid):
        await followups.inbound(db, "sms", form.get("From", ""), form["Body"])
    await db.commit()
    return Response("<Response></Response>", media_type="application/xml")
