"""Database engine, sessions, the declarative base, and the tenant context.

Every tenant table carries workspace_id and has forced Row Level Security. PostgreSQL decides
which rows a statement can see from two transaction-local settings that are written here at
the start of every transaction:

    app.workspace_id   the workspace this session works for (policies compare against it)
    app.user_id        the signed-in staff member, empty for the AI, webhooks and the worker
                       (the visit trigger refuses a confirmation without it)

A session without a workspace sees nothing and can write nothing: it fails closed."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, MetaData, event, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, declared_attr, mapped_column

from app.settings import get_settings

NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}
WORKSPACE_DEFAULT = "(NULLIF(current_setting('app.workspace_id'::text, true), ''::text))::uuid"


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


class Tenant:
    """Mixin for every tenant-owned table. The column fills itself from the session's
    workspace, and the row policy refuses any other value."""

    @declared_attr
    def workspace_id(cls) -> Mapped[uuid.UUID]:  # noqa: N805
        return mapped_column(
            UUID(as_uuid=True),
            ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
            server_default=text(WORKSPACE_DEFAULT),
        )


def now() -> datetime:
    return datetime.now(UTC)


def new_id() -> uuid.UUID:
    return uuid.uuid4()


def created_col() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), default=now, nullable=False)


# ---------------------------------------------------------------- tenant context

# For code without a request (seed, worker, background tasks). Request sessions never read it:
# they carry their own value in session.info, so a forgotten check cannot inherit a tenant.
_workspace: ContextVar[uuid.UUID | None] = ContextVar("estara_workspace", default=None)


@contextmanager
def workspace_context(workspace_id: uuid.UUID | None) -> Iterator[None]:
    token = _workspace.set(workspace_id)
    try:
        yield
    finally:
        _workspace.reset(token)


def workspace_of(db: AsyncSession | Session) -> uuid.UUID | None:
    if "workspace_id" in db.info:
        return db.info["workspace_id"]
    return _workspace.get()


_SET = text(
    "SELECT set_config('app.workspace_id', :ws, true), set_config('app.user_id', :uid, true)"
)


def _values(db: AsyncSession | Session) -> dict[str, str]:
    ws, uid = workspace_of(db), db.info.get("user_id")
    return {"ws": str(ws) if ws else "", "uid": str(uid) if uid else ""}


@event.listens_for(Session, "after_begin")
def _apply_context(session: Session, transaction: Any, connection: Any) -> None:
    connection.execute(_SET, _values(session))


async def set_workspace(
    db: AsyncSession, workspace_id: uuid.UUID | None, *, user_id: uuid.UUID | None = None
) -> None:
    """Point an open session at a workspace (and optionally the staff member acting)."""
    db.info["workspace_id"] = workspace_id
    db.info["user_id"] = user_id
    if db.in_transaction():
        await db.execute(_SET, _values(db))


# ---------------------------------------------------------------- engine and sessions

_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None


def make_engine(url: str) -> AsyncEngine:
    # Supabase's pooler (transaction mode) cannot keep prepared statements.
    return create_async_engine(
        url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=10,
        connect_args={"prepare_threshold": None},
    )


def sessionmaker() -> async_sessionmaker[AsyncSession]:
    global _engine, _sessionmaker
    if _sessionmaker is None:
        _engine = make_engine(get_settings().database_url)
        _sessionmaker = async_sessionmaker(_engine, expire_on_commit=False)
    return _sessionmaker


def get_engine() -> AsyncEngine:
    sessionmaker()
    assert _engine is not None
    return _engine


def set_engine(engine: AsyncEngine | None) -> None:
    """Tests point the app at their own database."""
    global _engine, _sessionmaker
    _engine = engine
    _sessionmaker = async_sessionmaker(engine, expire_on_commit=False) if engine else None


async def get_db() -> AsyncIterator[AsyncSession]:
    """A request's session. It starts without a workspace; authentication sets it."""
    async with sessionmaker()() as session:
        session.info["workspace_id"] = None
        yield session
