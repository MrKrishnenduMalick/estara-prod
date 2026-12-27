"""Refuses to run the application with a database role that could see across clients."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def problems(db: AsyncSession) -> list[str]:
    """What is wrong with the role this process connects as (empty = safe)."""
    row = (
        await db.execute(
            text(
                """
                SELECT current_user AS name, r.rolsuper, r.rolbypassrls,
                  (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                   WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
                     AND pg_has_role(current_user, c.relowner, 'USAGE')) AS owned,
                  (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                   JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'workspace_id'
                   WHERE n.nspname = 'public' AND c.relkind = 'r'
                     AND NOT (c.relrowsecurity AND c.relforcerowsecurity)) AS unprotected
                FROM pg_roles r WHERE r.rolname = current_user
                """
            )
        )
    ).one()
    out = []
    if row.rolsuper:
        out.append(f"database role {row.name} is a superuser")
    if row.rolbypassrls:
        out.append(f"database role {row.name} can bypass Row Level Security")
    if row.owned:
        out.append(f"database role {row.name} owns {row.owned} application table(s)")
    if row.unprotected:
        out.append(f"{row.unprotected} client table(s) do not have forced Row Level Security")
    return out
