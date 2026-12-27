"""Sending one follow-up message. Each sender returns the provider's message id or raises
SendError, which says whether trying again can help."""

from __future__ import annotations

import asyncio
import re
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import make_msgid
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.providers import store
from app.providers.http import message_of

transport: httpx.AsyncBaseTransport | None = None  # tests put fake providers here


class SendError(RuntimeError):
    def __init__(self, message: str, *, retry: bool) -> None:
        super().__init__(message)
        self.retry = retry


async def _config(db: AsyncSession, provider: str) -> dict[str, Any]:
    c = await store.load(db, provider)
    if c is None:
        raise SendError(f"{provider} is not connected", retry=False)
    return c


def smtp_connect(c: dict[str, Any]) -> smtplib.SMTP:
    host, port = str(c["host"]), int(c.get("port") or 587)
    context = ssl.create_default_context()
    if port == 465:
        s: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=15, context=context)
    else:
        s = smtplib.SMTP(host, port, timeout=15)
        s.starttls(context=context)
    if c.get("username"):
        s.login(c["username"], c.get("password") or "")
    return s


async def email(db: AsyncSession, m: dict[str, Any]) -> str:
    c = await _config(db, "email")
    msg = EmailMessage()
    msg["From"], msg["To"] = c["from_address"], m["to"]
    msg["Subject"] = re.sub(r"[\r\n]+", " ", m["subject"])
    if c.get("reply_to"):
        msg["Reply-To"] = c["reply_to"]
    msg["List-Unsubscribe"] = f"<mailto:{c.get('reply_to') or c['from_address']}?subject=STOP>"
    msg["Message-ID"] = make_msgid("estara", c["from_address"].split("@")[1])
    msg.set_content(m["body"])

    def go() -> None:
        with smtp_connect(c) as s:
            s.send_message(msg)

    try:
        await asyncio.to_thread(go)
    except (smtplib.SMTPAuthenticationError, smtplib.SMTPRecipientsRefused) as exc:
        raise SendError(f"Mail server refused: {type(exc).__name__}", retry=False) from None
    except (smtplib.SMTPException, OSError) as exc:
        raise SendError(f"Mail server problem: {type(exc).__name__}", retry=True) from None
    return str(msg["Message-ID"])


async def _post(url: str, **kw: Any) -> httpx.Response:
    try:
        async with httpx.AsyncClient(timeout=15, transport=transport) as http:
            r = await http.post(url, **kw)
    except httpx.ConnectError as exc:
        raise SendError(f"Could not connect: {type(exc).__name__}", retry=True) from None
    except httpx.HTTPError as exc:
        # The request may have been accepted: sending again could message the buyer twice.
        raise SendError(f"No answer after sending: {type(exc).__name__}", retry=False) from None
    if r.status_code >= 300:
        raise SendError(message_of(r), retry=r.status_code in (429, 500, 502, 503))
    return r


async def whatsapp(db: AsyncSession, m: dict[str, Any]) -> str:
    c = await _config(db, "whatsapp")
    components = (
        [{"type": "body", "parameters": [{"type": "text", "text": p} for p in m["parameters"]]}]
        if m["parameters"]
        else []
    )
    version = c.get("api_version") or "v23.0"
    r = await _post(
        f"https://graph.facebook.com/{version}/{c['phone_number_id']}/messages",
        headers={"Authorization": f"Bearer {c['access_token']}"},
        json={
            "messaging_product": "whatsapp",
            "to": re.sub(r"\D", "", m["to"]),
            "type": "template",
            "template": {
                "name": m["template"],
                "language": {"code": m["language"]},
                "components": components,
            },
        },
    )
    return str((r.json().get("messages") or [{}])[0].get("id") or "sent")


async def sms(db: AsyncSession, m: dict[str, Any]) -> str:
    c = await _config(db, "twilio")
    if not c.get("sms_from"):
        raise SendError("No SMS sender number is set on the Twilio connection", retry=False)
    r = await _post(
        f"https://api.twilio.com/2010-04-01/Accounts/{c['account_sid']}/Messages.json",
        auth=(c["account_sid"], c["auth_token"]),
        data={"To": m["to"], "From": c["sms_from"], "Body": m["body"][:600]},
    )
    return str(r.json().get("sid") or "sent")


SENDERS = {"email": email, "whatsapp": whatsapp, "sms": sms}
