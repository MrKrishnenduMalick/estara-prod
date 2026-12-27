"""Rumik Silk Mulberry for Dograh.

Dograh has no Rumik provider, but it can speak through any OpenAI-compatible speech endpoint
(its "Local Models (Speaches)" voice provider: POST {base}/audio/speech with input, model,
voice and response_format "pcm", expecting 24 kHz mono 16-bit PCM). Mulberry's PCM output is
exactly that format, so this route translates one into the other and streams the audio on."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app import tokens
from app.db import get_db
from app.models import ApiToken
from app.providers import store
from app.providers.http import message_of

log = logging.getLogger("estara.tts")
router = APIRouter(prefix="/api/voice/tts/v1", tags=["voice bridge"])
RUMIK_URL = "https://silk-api.rumik.ai/v1/tts"
SPEAKERS = [
    "emma",
    "mia",
    "sophia",
    "ava",
    "ira",
    "siya",
    "aisha",
    "zoya",
    "lucas",
    "noah",
    "theo",
    "adam",
]
DEFAULT_VOICE = (
    "a warm, clear, professional female consultant in her thirties, friendly and unhurried, "
    "natural conversational pace"
)
transport: httpx.AsyncBaseTransport | None = None  # tests put a fake Rumik here


class Speech(BaseModel):
    input: str = Field(min_length=1, max_length=4000)
    model: str = "mulberry"
    voice: str = "estara"
    response_format: str = "pcm"
    instructions: str | None = None
    speed: float | None = None  # Mulberry has no speed setting: pace is part of the description


def rumik_body(text: str, voice: str, c: dict[str, Any]) -> dict[str, Any]:
    speaker = voice.lower() if voice.lower() in SPEAKERS else (c.get("speaker") or "").lower()
    return {
        "model": "mulberry",
        "text": text,
        "description": c.get("voice_description") or DEFAULT_VOICE,
        "audio_format": "pcm",
        **({"speaker": speaker} if speaker in SPEAKERS else {}),
    }


def pieces(text: str, limit: int = 1900) -> list[str]:
    """Rumik takes at most 2,000 characters a request: split at a sentence or a space."""
    out = []
    while len(text) > limit:
        cut = max(text.rfind(x, 0, limit) for x in (". ", "? ", "! ", "। "))
        cut = cut + 1 if cut > 200 else text.rfind(" ", 0, limit)
        cut = cut if cut > 0 else limit
        out.append(text[:cut].strip())
        text = text[cut:].strip()
    return [*out, text] if text else out


@router.post("/audio/speech")
async def speech(
    body: Speech,
    db: Annotated[AsyncSession, Depends(get_db)],
    _: Annotated[ApiToken, Depends(tokens.provider("tts"))],
) -> StreamingResponse:
    if body.response_format != "pcm":
        raise HTTPException(400, "Only pcm is available")
    c = await store.load(db, "rumik")
    await db.commit()  # give the connection back before a long stream
    if not c or not c.get("api_key"):
        raise HTTPException(503, "Rumik is not connected in ESTARA")
    texts = pieces(body.input)
    http = httpx.AsyncClient(timeout=httpx.Timeout(20, connect=5), transport=transport)

    async def open_(text: str) -> httpx.Response:
        """One retry on 502/503, which Rumik does not charge for."""
        for again in (0, 1):
            r = await http.send(
                http.build_request(
                    "POST",
                    RUMIK_URL,
                    json=rumik_body(text, body.voice, c),
                    headers={"Authorization": f"Bearer {c['api_key']}"},
                ),
                stream=True,
            )
            if r.status_code not in (502, 503) or again:
                return r
            await r.aclose()
        raise AssertionError

    try:
        first = await open_(texts[0])
        if first.status_code != 200:
            await first.aread()
            detail = message_of(first)
            await first.aclose()
            await http.aclose()
            log.warning("rumik answered %s: %s", first.status_code, detail)
            raise HTTPException(429 if first.status_code == 429 else 502, f"Rumik: {detail}")
    except httpx.HTTPError as exc:
        await http.aclose()
        raise HTTPException(504, f"Rumik did not answer ({type(exc).__name__})") from None

    async def audio() -> AsyncIterator[bytes]:
        r = first
        try:
            for i in range(len(texts)):
                if i:
                    r = await open_(texts[i])
                    if r.status_code != 200:
                        log.warning("rumik stopped after %s of %s parts", i, len(texts))
                        return
                odd = b""  # never split a 16-bit sample across two chunks
                async for chunk in r.aiter_bytes():
                    chunk = odd + chunk
                    odd = chunk[-1:] if len(chunk) % 2 else b""
                    if out := chunk[: len(chunk) - len(odd)]:
                        yield out
                await r.aclose()
        finally:
            await r.aclose()
            await http.aclose()

    return StreamingResponse(
        audio(), media_type="audio/pcm", headers={"X-Audio-Format": "s16le;rate=24000;channels=1"}
    )
