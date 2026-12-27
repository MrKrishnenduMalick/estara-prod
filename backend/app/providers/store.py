"""Reading and saving one provider's settings. Secrets are sealed field by field; the
dashboard only ever sees the last four characters."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import secretbox
from app.db import workspace_of
from app.models import Integration


def _purpose(provider: str, field: str) -> str:
    return f"integration:{provider}:{field}"


async def row(db: AsyncSession, provider: str) -> Integration | None:
    return await db.scalar(select(Integration).where(Integration.provider == provider))


async def load(db: AsyncSession, provider: str) -> dict[str, Any] | None:
    """Settings with secrets opened, for server-side use only. None when not connected."""
    r = await row(db, provider)
    if r is None or not r.enabled or not (r.config or r.secrets):
        return None
    ws = workspace_of(db)
    return dict(r.config) | {
        f: secretbox.open_(v, ws, _purpose(provider, f)) for f, v in r.secrets.items()
    }


async def save(
    db: AsyncSession,
    provider: str,
    config: dict[str, Any],
    secrets: dict[str, str],
    actor: str,
) -> Integration:
    """Merge: a secret left out keeps its saved value."""
    r = await row(db, provider)
    if r is None:
        r = Integration(provider=provider, config={}, secrets={}, hints={}, info={})
        db.add(r)
    ws = workspace_of(db)
    r.config = {k: v for k, v in {**r.config, **config}.items() if v not in (None, "")}
    if secrets:
        r.secrets = {
            **r.secrets,
            **{f: secretbox.seal(v, ws, _purpose(provider, f)) for f, v in secrets.items()},
        }
        r.hints = {**r.hints, **{f: secretbox.last4(v) for f, v in secrets.items()}}
        r.rotated_at = datetime.now(UTC)
    r.enabled, r.updated_by = True, actor
    await db.flush()
    return r


async def note(db: AsyncSession, provider: str, **info: Any) -> None:
    r = await row(db, provider)
    if r is not None:
        r.info = {**(r.info or {}), **info}
