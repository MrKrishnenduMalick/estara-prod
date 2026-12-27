"""The Dograh REST API, as published in its source (api/routes, December 2026). Paths live
under /api/v1 and authenticate with an API key in the X-API-Key header."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from app.providers.http import UrlError, check_url, message_of

DOWNLOAD = re.compile(r"^/api/v1/public/download/workflow/[\w-]+/(transcript|recording)$")
LOOPBACK = ("localhost", "127.0.0.1", "::1")
MAX_TRANSCRIPT, MAX_AUDIO = 5_000_000, 200_000_000


class DograhError(RuntimeError):
    def __init__(self, message: str, status: int | None = None, *, retry: bool = False) -> None:
        super().__init__(message)
        self.status = status
        self.retry = retry


class Dograh:
    def __init__(
        self, base_url: str, api_key: str, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self.base = base_url.rstrip("/").removesuffix("/api/v1")
        self.key = api_key
        self.transport = transport

    def _http(self, timeout: float = 20, **kw: Any) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=timeout, transport=self.transport, **kw)

    async def call(self, method: str, path: str, body: Any = None) -> Any:
        try:
            await check_url(self.base)
            async with self._http() as http:
                r = await http.request(
                    method,
                    f"{self.base}/api/v1{path}",
                    json=body,
                    headers={"X-API-Key": self.key},
                )
        except UrlError as exc:
            raise DograhError(str(exc)) from None
        except httpx.HTTPError as exc:
            raise DograhError(f"Dograh is unreachable ({type(exc).__name__})", retry=True) from None
        if r.status_code >= 300:
            raise DograhError(
                message_of(r), r.status_code, retry=r.status_code in (429, 500, 502, 503, 504)
            )
        return r.json() if r.content else None

    async def health(self) -> Any:
        return await self.call("GET", "/health")

    async def workflows(self) -> list[dict[str, Any]]:
        return await self.call("GET", "/workflow/fetch")

    async def workflow(self, workflow_id: str) -> dict[str, Any]:
        return await self.call("GET", f"/workflow/fetch/{int(workflow_id)}")

    async def run(self, workflow_id: str, run_id: str) -> dict[str, Any]:
        return await self.call("GET", f"/workflow/{int(workflow_id)}/runs/{int(run_id)}")

    async def artifact(self, url: str, limit: int) -> tuple[bytes, str | None]:
        """Download a transcript or recording. Dograh writes the link with its own idea of its
        address (a tunnel, or localhost), so only the path is used, on the connected server; any
        other link is refused. One redirect to Dograh's storage is then followed."""
        ours, theirs = urlsplit(self.base), urlsplit(url)
        if DOWNLOAD.match(theirs.path):
            url = self.base + theirs.path
        elif not theirs.scheme:
            url = self.base + "/" + url.lstrip("/")
        elif (theirs.hostname, theirs.port) != (ours.hostname, ours.port):
            raise DograhError("The file link is not on the connected Dograh server")
        try:
            async with self._http(60) as http:
                r = await self._fetch(http, url, limit)
                if r[0] in (301, 302, 303, 307, 308):
                    target = urlsplit(r[3] or "")
                    if not target.hostname:
                        raise DograhError("Dograh sent an empty redirect", retry=True)
                    host = None
                    if target.hostname in LOOPBACK and ours.hostname not in LOOPBACK:
                        # "localhost" means Dograh's machine, not this one. The signed link
                        # covers the original host name, so that is still what is sent.
                        host = target.netloc
                        port = f":{target.port}" if target.port else ""
                        target = target._replace(netloc=f"{ours.hostname}{port}")
                    elif target.hostname != ours.hostname:
                        await check_url(urlunsplit(target))
                    r = await self._fetch(http, urlunsplit(target), limit, host)
        except UrlError as exc:
            raise DograhError(f"File storage address refused: {exc}") from None
        except httpx.HTTPError as exc:
            raise DograhError(f"Download failed ({type(exc).__name__})", retry=True) from None
        if r[0] != 200:
            raise DograhError(
                f"Download failed (HTTP {r[0]})", r[0], retry=r[0] in (404, 429) or r[0] >= 500
            )
        return r[1], r[2]

    @staticmethod
    async def _fetch(
        http: httpx.AsyncClient, url: str, limit: int, host: str | None = None
    ) -> tuple[int, bytes, str | None, str | None]:
        async with http.stream(
            "GET", url, follow_redirects=False, headers={"Host": host} if host else None
        ) as r:
            data = bytearray()
            if r.status_code == 200:
                async for chunk in r.aiter_bytes():
                    data += chunk
                    if len(data) > limit:
                        raise DograhError("The file is larger than allowed")
            return (
                r.status_code,
                bytes(data),
                r.headers.get("content-type", "").split(";")[0] or None,
                r.headers.get("location"),
            )
