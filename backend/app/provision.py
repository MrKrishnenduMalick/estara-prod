"""Operator commands. They use the database owner's connection (MIGRATION_DATABASE_URL) for
the few things the application role may not do, then the restricted role for everything else.

    python -m app.provision init                 migrate, sync roles, first workspace, demo data
    python -m app.provision create-workspace --slug acme --company "Acme Homes" \\
            --market AE --timezone Asia/Dubai --admin-email it@acme.example --admin-name "Asha"
    python -m app.provision list
    python -m app.provision suspend --slug acme  (and: resume)
    python -m app.provision rotate-secrets       re-encrypt with the current master key
    python -m app.provision check                configuration and database-role safety

There is deliberately no API for creating or suspending workspaces."""

from __future__ import annotations

import argparse
import asyncio
import re
import secrets
import sys
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import dbguard, secretbox, vocab, workspace
from app.db import make_engine, sessionmaker, set_workspace, workspace_context
from app.models import ApiToken, Integration, LlmKey, Role, TeamMember, Workspace
from app.settings import get_settings

SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,46}[a-z0-9]$")
MARKET_ZONES = {
    "AE": "Asia/Dubai",
    "US": "America/New_York",
    "GB": "Europe/London",
    "AU": "Australia/Sydney",
    "IN": "Asia/Kolkata",
}


def migrate() -> None:
    from alembic.config import Config

    from alembic import command

    here = Path(__file__).resolve().parents[1]
    cfg = Config(str(here / "alembic.ini"))
    cfg.set_main_option("script_location", str(here / "alembic"))
    cfg.attributes["url"] = get_settings().owner_url
    command.upgrade(cfg, "head")


async def with_owner(fn: Any) -> Any:
    engine = make_engine(get_settings().owner_url)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            out = await fn(db)
            await db.commit()
            return out
    finally:
        await engine.dispose()


async def prepare_roles(db: AsyncSession) -> None:
    """The permission catalogue, and the application role's password (from DATABASE_URL)."""
    for name, (label, perms) in vocab.ROLES.items():
        role = await db.get(Role, name)
        if role is None:
            db.add(Role(name=name, label=label, permissions=perms))
        else:
            role.label, role.permissions = label, perms
    url = make_url(get_settings().database_url)
    # Supabase's pooler writes the user as estara_app.<project ref>
    if (url.username or "").split(".")[0] == "estara_app" and url.password:
        quoted = await db.scalar(text("SELECT quote_literal(:p)"), {"p": url.password})
        sql = f"ALTER ROLE estara_app LOGIN PASSWORD {quoted}".replace(":", r"\:")
        try:
            async with db.begin_nested():
                await db.execute(text(sql))
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", "") != "42501":
                raise
            # The role was made by another administrator of this database server.
            print(
                "[init] NOTE: could not set the password of role estara_app. If the next step "
                "cannot sign in, an administrator must run: ALTER ROLE estara_app LOGIN PASSWORD "
                "'<the password in DATABASE_URL>'"
            )


async def create(
    slug: str,
    company: str,
    *,
    agent: str = "Tara",
    market: str = "AE",
    timezone: str | None = None,
    demo: bool = False,
    admin_email: str | None = None,
    admin_name: str | None = None,
) -> dict[str, Any]:
    if not SLUG.match(slug):
        raise SystemExit("The slug must be 3-48 characters: a-z, 0-9 and hyphens")
    if market not in MARKET_ZONES:
        raise SystemExit(f"Market must be one of {', '.join(MARKET_ZONES)}")

    async def add(db: AsyncSession) -> uuid.UUID:
        if await db.scalar(select(Workspace.id).where(Workspace.slug == slug)):
            raise SystemExit(f"A workspace named {slug} already exists")
        w = Workspace(
            slug=slug,
            company_name=company,
            agent_name=agent,
            market=market,
            timezone=timezone or MARKET_ZONES[market],
            is_demo=demo,
        )
        db.add(w)
        await db.flush()
        return w.id

    ws = await with_owner(add)
    out: dict[str, Any] = {"workspace": slug, "id": str(ws)}
    async with sessionmaker()() as db:
        await workspace.use(db, ws)
        from app.onboarding import defaults

        await defaults.ensure(db)
        if admin_email:
            from app.auth import hash_password

            local = get_settings().auth_mode == "local"
            password = secrets.token_urlsafe(15) if local else None
            db.add(
                TeamMember(
                    email=admin_email.lower(),
                    full_name=admin_name or admin_email.split("@")[0],
                    role="admin",
                    password_hash=hash_password(password) if password else None,
                )
            )
            out["admin"] = admin_email.lower()
            out["next"] = (
                f"First password (shown once): {password}"
                if password
                else "Invite this address in Supabase: Authentication > Users > Invite user"
            )
        await db.commit()
    return out


async def ensure_first_workspace() -> uuid.UUID:
    s = get_settings()

    async def find(db: AsyncSession) -> uuid.UUID | None:
        return await db.scalar(select(Workspace.id).where(Workspace.slug == s.default_workspace))

    found = await with_owner(find)
    if found:
        return found
    out = await create(
        s.default_workspace,
        s.company_name,
        agent=s.agent_name,
        market=s.default_market,
        demo=s.demo_mode,
    )
    return uuid.UUID(out["id"])


async def init() -> None:
    await with_owner(prepare_roles)
    ws = await ensure_first_workspace()
    from app.demo import seed

    with workspace_context(ws):
        print(f"[init] {await seed.run(ws)}")


async def rotate_secrets() -> dict[str, int]:
    """Re-encrypt every stored credential that uses an older master key."""
    kid, n = secretbox.current_key_id(), 0

    async def everyone(db: AsyncSession) -> list[uuid.UUID]:
        return list(await db.scalars(select(Workspace.id)))  # suspended ones too

    ids = await with_owner(everyone)

    def again(token: str, ws: uuid.UUID, purpose: str) -> str:
        nonlocal n
        if not token or token.split(".")[1] == kid:  # a revoked key has nothing left to rotate
            return token
        n += 1
        return secretbox.seal(secretbox.open_(token, ws, purpose), ws, purpose)

    for ws in ids:
        async with sessionmaker()() as db:
            await set_workspace(db, ws)
            for k in await db.scalars(select(LlmKey)):
                k.secret_enc = again(k.secret_enc, ws, "llm-key")
            for i in await db.scalars(select(Integration)):
                i.secrets = {
                    f: again(v, ws, f"integration:{i.provider}:{f}") for f, v in i.secrets.items()
                }
            for m in await db.scalars(
                select(TeamMember).where(TeamMember.mfa_secret_enc.is_not(None))
            ):
                m.mfa_secret_enc = again(m.mfa_secret_enc, ws, f"mfa:{m.id}")
            await db.commit()
    return {"workspaces": len(ids), "re_encrypted": n}


async def check() -> int:
    issues = get_settings().problems()
    async with sessionmaker()() as db:
        issues += await dbguard.problems(db)
        await db.scalar(select(ApiToken.id).limit(1))  # the role can read its tables
        have = set(await db.scalars(text("SELECT extname FROM pg_extension")))
    for x, why in (
        ("vector", "document search runs in Python instead"),
        ("pg_trgm", "misheard project names are not suggested"),
        ("postgis", "distances use a formula instead"),
    ):
        if x not in have:
            print(
                f"NOTE: extension {x} is not installed ({why}). A database administrator can "
                f"run: CREATE EXTENSION {x}; before the first migration"
            )
    for i in issues:
        print("PROBLEM:", i)
    print("OK" if not issues else f"{len(issues)} problem(s)")
    return 1 if issues else 0


async def _status(slug: str, status: str) -> str:
    async def change(db: AsyncSession) -> str:
        w = await db.scalar(select(Workspace).where(Workspace.slug == slug))
        if w is None:
            raise SystemExit(f"No workspace named {slug}")
        w.status = status
        return f"{slug}: {status}"

    return await with_owner(change)


async def _list(db: AsyncSession) -> list[str]:
    return [
        f"{w.slug:24} {w.status:10} {w.market}  {'demo ' if w.is_demo else ''}{w.company_name}"
        for w in await db.scalars(select(Workspace).order_by(Workspace.slug))
    ]


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.provision")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("init", "migrate", "list", "rotate-secrets", "check"):
        sub.add_parser(name)
    c = sub.add_parser("create-workspace")
    c.add_argument("--slug", required=True)
    c.add_argument("--company", required=True)
    c.add_argument("--agent", default="Tara")
    c.add_argument("--market", default="AE", type=str.upper)
    c.add_argument("--timezone")
    c.add_argument("--admin-email", required=True)
    c.add_argument("--admin-name")
    c.add_argument("--demo", action="store_true")
    for name in ("suspend", "resume"):
        sub.add_parser(name).add_argument("--slug", required=True)
    a = ap.parse_args(argv)
    if a.cmd in ("init", "migrate"):
        migrate()
        if a.cmd == "init":
            asyncio.run(init())
        return 0
    if a.cmd == "list":
        print("\n".join(asyncio.run(with_owner(_list))) or "No workspaces")
    elif a.cmd == "check":
        return asyncio.run(check())
    elif a.cmd == "rotate-secrets":
        print(asyncio.run(rotate_secrets()))
    elif a.cmd == "create-workspace":
        out = asyncio.run(
            create(
                a.slug,
                a.company,
                agent=a.agent,
                market=a.market,
                timezone=a.timezone,
                demo=a.demo,
                admin_email=a.admin_email,
                admin_name=a.admin_name,
            )
        )
        print("\n".join(f"{k}: {v}" for k, v in out.items()))
    else:
        print(asyncio.run(_status(a.slug, "suspended" if a.cmd == "suspend" else "active")))
    return 0


if __name__ == "__main__":
    try:
        code = main(sys.argv[1:])
    except OperationalError as exc:
        reason = str(exc.orig).strip().splitlines()[-1]
        raise SystemExit(
            f"Could not use the database: {reason}\nCheck DATABASE_URL and MIGRATION_DATABASE_URL "
            "in backend/.env, and that the database is running (docs/TROUBLESHOOTING.md)."
        ) from None
    raise SystemExit(code)
