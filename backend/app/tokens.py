"""Tokens providers use to call ESTARA (Dograh's tools, webhook and voice bridge). Shown once,
stored as SHA-256 only, scoped to one workspace and one purpose, revocable at any time."""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app import workspace
from app.db import get_db
from app.models import ApiToken


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def issue(db: AsyncSession, kind: str, actor: str) -> str:
    """Make a new token and revoke the earlier ones of this kind."""
    await db.execute(
        update(ApiToken)
        .where(ApiToken.kind == kind, ApiToken.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC))
    )
    token = f"est_{kind}_{secrets.token_urlsafe(36)}"
    db.add(ApiToken(kind=kind, token_hash=digest(token), last4=token[-4:], created_by=actor))
    await db.flush()
    return token


async def current(db: AsyncSession, kind: str) -> ApiToken | None:
    return await db.scalar(
        select(ApiToken)
        .where(ApiToken.kind == kind, ApiToken.revoked_at.is_(None))
        .order_by(ApiToken.created_at.desc())
        .limit(1)
    )


def provider(kind: str):  # noqa: ANN201
    """Authenticate a provider and scope the session to its workspace. The workspace comes
    from the token alone, never from anything in the request."""

    async def check(request: Request, db: Annotated[AsyncSession, Depends(get_db)]) -> ApiToken:
        header = request.headers.get("authorization", "")
        token = header[7:].strip() if header.lower().startswith("bearer ") else ""
        found = await workspace.resolve_token(db, digest(token)) if token else None
        if found is None or found["kind"] != kind:
            raise HTTPException(401, "Unknown or revoked token")
        await workspace.use(db, found["workspace_id"])
        row = await db.get(ApiToken, found["token_id"])
        row.last_used_at = datetime.now(UTC)
        return row

    return check
