"""The current workspace's profile (company and agent name, market, demo or live), and the
lookups that must happen before a workspace is known.

Those lookups go through SECURITY DEFINER functions in the estara_sys schema (migration 0007),
which return only identifiers: the application role cannot list or read other workspaces."""

from __future__ import annotations

import uuid
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import set_workspace
from app.settings import get_settings


@dataclass(frozen=True)
class Profile:
    id: uuid.UUID | None = None
    slug: str = ""
    company_name: str = ""
    agent_name: str = ""
    market: str = ""
    timezone: str = "Asia/Dubai"
    is_demo: bool = False
    settings: dict[str, Any] = field(default_factory=dict)


_profile: ContextVar[Profile | None] = ContextVar("estara_profile", default=None)


def profile() -> Profile:
    p = _profile.get()
    if p is not None:
        return p
    s = get_settings()
    return Profile(
        company_name=s.company_name,
        agent_name=s.agent_name,
        market=s.default_market,
        is_demo=s.demo_mode,
    )


def company_name() -> str:
    return profile().company_name


def agent_name() -> str:
    return profile().agent_name


def is_demo() -> bool:
    return profile().is_demo


async def use(
    db: AsyncSession, workspace_id: uuid.UUID, *, user_id: uuid.UUID | None = None
) -> Profile:
    """Scope the session to a workspace and load its profile for this request or task."""
    from app.models import Workspace

    await set_workspace(db, workspace_id, user_id=user_id)
    row = await db.get(Workspace, workspace_id)
    if row is None:
        raise LookupError("Workspace not found")
    p = Profile(
        id=row.id,
        slug=row.slug,
        company_name=row.company_name,
        agent_name=row.agent_name,
        market=row.market,
        timezone=row.timezone,
        is_demo=row.is_demo,
        settings=row.settings or {},
    )
    _profile.set(p)
    return p


async def resolve_slug(db: AsyncSession, slug: str) -> uuid.UUID | None:
    return await db.scalar(text("SELECT estara_sys.resolve_workspace(:s)"), {"s": slug})


async def resolve_public(db: AsyncSession, slug: str | None) -> uuid.UUID | None:
    """The workspace a public page belongs to: the one named, else the deployment's own."""
    return await resolve_slug(db, slug or get_settings().default_workspace)


async def memberships(db: AsyncSession, email: str) -> list[dict[str, Any]]:
    rows = await db.execute(
        text("SELECT workspace_id, member_id, slug, name FROM estara_sys.resolve_login(:e)"),
        {"e": email.lower()},
    )
    return [dict(r._mapping) for r in rows]


async def resolve_token(db: AsyncSession, token_hash: str) -> dict[str, Any] | None:
    row = (
        await db.execute(
            text("SELECT workspace_id, token_id, kind FROM estara_sys.resolve_token(:h)"),
            {"h": token_hash},
        )
    ).first()
    return dict(row._mapping) if row else None


async def active_ids(db: AsyncSession) -> list[uuid.UUID]:
    """For the worker, which then handles one workspace at a time."""
    return list(await db.scalars(text("SELECT id FROM estara_sys.active_workspaces() AS id")))


def setting(key: str, default: Any = None) -> Any:
    v = profile().settings.get(key)
    return default if v is None else v


def transfer_number() -> str:
    """The sales team's number for warm transfers (E.164), or empty: offer a callback."""
    return str(setting("transfer_number", "") or "")
