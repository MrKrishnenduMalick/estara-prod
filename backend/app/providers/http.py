"""Outbound calls to providers: address checks and one vocabulary for what went wrong."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.settings import get_settings

# The eight states shown everywhere in the dashboard.
STATES = (
    "not_configured",
    "configuration_required",
    "connected",
    "healthy",
    "degraded",
    "authentication_failed",
    "quota_exhausted",
    "temporarily_unavailable",
)


class UrlError(ValueError):
    pass


async def check_url(url: str) -> str:
    """Refuse addresses that could turn ESTARA into a way into a private network. A laptop or
    office install may allow them (ALLOW_PRIVATE_PROVIDER_URLS), a public one must not."""
    parts = urlsplit((url or "").strip())
    if parts.scheme not in ("https", "http") or not parts.hostname or parts.username:
        raise UrlError("Enter a full address starting with https://")
    if get_settings().allow_private_provider_urls:
        return url.strip().rstrip("/")
    if parts.scheme != "https":
        raise UrlError("The address must use https")
    try:
        found = await asyncio.get_running_loop().getaddrinfo(
            parts.hostname, parts.port or 443, type=socket.SOCK_STREAM
        )
    except OSError:
        raise UrlError("That address could not be found") from None
    for *_x, addr in found:
        if not ipaddress.ip_address(addr[0]).is_global:
            raise UrlError("Private network addresses are not allowed on this server")
    return url.strip().rstrip("/")


@dataclass
class Outcome:
    """The result of a connection test."""

    state: str
    detail: str
    latency_ms: int | None = None
    info: dict[str, Any] | None = None

    @property
    def ok(self) -> bool:
        return self.state in ("connected", "healthy")


def retry_after(headers: httpx.Headers) -> float | None:
    raw = headers.get("retry-after")
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    try:
        return max(0.0, (parsedate_to_datetime(raw) - datetime.now(UTC)).total_seconds())
    except (TypeError, ValueError):
        return None


def message_of(r: httpx.Response) -> str:
    """The provider's own words, shortened. Never the request, which holds the key."""
    try:
        body = r.json()
    except ValueError:
        return r.text[:200].strip() or f"HTTP {r.status_code}"
    if isinstance(body, list) and body:
        body = body[0]
    if isinstance(body, dict):
        for key in ("error", "message", "detail", "err_msg", "errors", "title"):
            v = body.get(key)
            if isinstance(v, dict):
                v = v.get("message") or v.get("status")
            if isinstance(v, list) and v:
                v = v[0].get("message") if isinstance(v[0], dict) else v[0]
            if v:
                return str(v)[:200]
    return f"HTTP {r.status_code}"


def outcome_of(r: httpx.Response, ok: str = "Connected", ms: int | None = None) -> Outcome:
    if r.status_code < 300:
        return Outcome("healthy", ok, ms)
    text = message_of(r)
    if r.status_code in (401, 403):
        return Outcome("authentication_failed", f"The provider refused the credentials: {text}", ms)
    if r.status_code == 402 or (
        r.status_code == 429 and any(w in text.lower() for w in ("quota", "credit", "billing"))
    ):
        return Outcome("quota_exhausted", f"No quota left: {text}", ms)
    if r.status_code == 429:
        return Outcome("degraded", f"Rate limited right now: {text}", ms)
    if r.status_code >= 500:
        return Outcome("temporarily_unavailable", f"The provider has a problem: {text}", ms)
    return Outcome("configuration_required", text, ms)


def unreachable(exc: Exception) -> Outcome:
    what = "did not answer in time" if isinstance(exc, httpx.TimeoutException) else "is unreachable"
    return Outcome("temporarily_unavailable", f"The service {what} ({type(exc).__name__})")
