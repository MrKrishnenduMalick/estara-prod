"""Private storage for recordings. Nothing here ever produces a public address: audio is read
by the API and streamed to a signed-in user who may hear it."""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx

from app.settings import get_settings


class StorageError(RuntimeError):
    pass


def _path(key: str) -> Path:
    root = Path(get_settings().storage_dir).resolve()
    p = (root / key).resolve()
    if not p.is_relative_to(root):
        raise StorageError("Bad storage key")
    return p


def _supabase(key: str) -> tuple[str, dict[str, str]]:
    s = get_settings()
    if not (s.supabase_url and s.supabase_service_key):
        raise StorageError("Supabase storage needs SUPABASE_URL and SUPABASE_SERVICE_KEY")
    token = s.supabase_service_key.get_secret_value()
    return (
        f"{s.supabase_url}/storage/v1/object/{s.storage_bucket}/{key}",
        {"Authorization": f"Bearer {token}", "apikey": token},
    )


async def put(key: str, data: bytes, content_type: str) -> None:
    if get_settings().storage_backend == "local":
        p = _path(key)

        def write() -> None:
            p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            p.write_bytes(data)
            p.chmod(0o600)

        await asyncio.to_thread(write)
        return
    url, headers = _supabase(key)
    async with httpx.AsyncClient(timeout=60) as http:
        r = await http.post(
            url, content=data, headers=headers | {"Content-Type": content_type, "x-upsert": "true"}
        )
    if r.status_code >= 300:
        raise StorageError(f"Storage refused the file (HTTP {r.status_code})")


async def get(key: str) -> bytes:
    if get_settings().storage_backend == "local":
        try:
            return await asyncio.to_thread(_path(key).read_bytes)
        except FileNotFoundError:
            raise StorageError("The recording file is missing") from None
    url, headers = _supabase(key)
    async with httpx.AsyncClient(timeout=60) as http:
        r = await http.get(url.replace("/object/", "/object/authenticated/", 1), headers=headers)
    if r.status_code >= 300:
        raise StorageError(f"Storage could not return the file (HTTP {r.status_code})")
    return r.content


async def delete(key: str) -> None:
    if get_settings().storage_backend == "local":
        await asyncio.to_thread(lambda: _path(key).unlink(missing_ok=True))
        return
    url, headers = _supabase(key)
    async with httpx.AsyncClient(timeout=30) as http:
        r = await http.request("DELETE", url, headers=headers)
    if r.status_code >= 300 and r.status_code != 404:
        raise StorageError(f"Storage could not delete the file (HTTP {r.status_code})")


async def bucket_is_private() -> bool | None:
    """None when it cannot be checked."""
    s = get_settings()
    if s.storage_backend == "local":
        return True
    _url, headers = _supabase("")
    async with httpx.AsyncClient(timeout=10) as http:
        r = await http.get(
            f"{s.supabase_url}/storage/v1/bucket/{s.storage_bucket}", headers=headers
        )
    return None if r.status_code >= 300 else not r.json().get("public", True)
