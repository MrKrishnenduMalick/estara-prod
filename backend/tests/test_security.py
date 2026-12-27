"""The database enforces isolation, staff-only confirmation and the append-only audit log by
itself. These tests go under the application and talk SQL as the restricted role."""

import asyncio
import uuid

import pytest
from conftest import ADMIN, AGENT, OTHER_WS, OWNER_DB, WS, login, make_workspace
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app import db as D
from app import dbguard, secretbox, workspace
from app.main import create_app
from app.models import (
    BuyerPreferences,
    Lead,
    Property,
    SiteVisit,
    TeamMember,
    VisitStatusHistory,
)
from app.visits import service as visits


async def _state(db, sql: str, **p) -> str | None:  # noqa: ANN001, ANN003
    """The SQLSTATE a statement fails with, or None."""
    try:
        async with db.begin_nested():
            await db.execute(text(sql), p)
    except DBAPIError as exc:
        return exc.orig.sqlstate
    return None


async def test_the_app_role_is_restricted(db) -> None:  # noqa: ANN001
    assert await dbguard.problems(db) == []
    who = (await db.execute(text("SELECT current_user, session_user"))).one()
    assert set(who) == {"estara_app"}
    assert await _state(db, "CREATE TABLE sneaky (id int)") == "42501"
    assert await _state(db, "ALTER TABLE leads DISABLE ROW LEVEL SECURITY") == "42501"
    assert await _state(db, "SET ROLE estara") == "42501"


async def test_the_guard_catches_an_unsafe_role(db) -> None:  # noqa: ANN001
    eng = D.make_engine(OWNER_DB)
    async with D.async_sessionmaker(eng)() as s:
        found = " ".join(await dbguard.problems(s))
    await eng.dispose()
    assert "superuser" in found and "owns" in found


async def test_every_client_table_has_forced_rls_and_a_workspace(db) -> None:  # noqa: ANN001
    rows = (
        await db.execute(
            text(
                """
                SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity,
                       EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = c.oid
                               AND a.attname = 'workspace_id' AND a.attnotnull) AS scoped
                FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public' AND c.relkind = 'r'
                  AND c.relname NOT IN ('alembic_version', 'spatial_ref_sys')
                """
            )
        )
    ).all()
    assert len(rows) >= 55
    for r in rows:
        assert r.relrowsecurity and r.relforcerowsecurity, r.relname
        assert r.scoped or r.relname in ("workspaces", "roles"), r.relname


@pytest.fixture
async def other(db, owner):  # noqa: ANN001, ANN201
    """A second client, with one lead and one unit."""
    await make_workspace(owner, OTHER_WS, "other-client", demo=False)
    async with D.sessionmaker()() as s:
        await D.set_workspace(s, OTHER_WS)
        lead = Lead(full_name="Their buyer", phone="+971501112222", preferences=BuyerPreferences())
        s.add(lead)
        await s.commit()
        return lead.id


async def test_cross_workspace_read_update_delete_insert(db, other) -> None:  # noqa: ANN001
    assert await db.get(Lead, other) is None
    n = await db.scalar(text("SELECT count(*) FROM leads WHERE id = :i"), {"i": other})
    assert n == 0
    r = await db.execute(text("UPDATE leads SET full_name = 'x' WHERE id = :i"), {"i": other})
    assert r.rowcount == 0
    r = await db.execute(text("DELETE FROM leads WHERE id = :i"), {"i": other})
    assert r.rowcount == 0
    # Writing a row into another workspace, or moving one there, is refused.
    sql = (
        "INSERT INTO contacts (workspace_id, full_name, created_at, updated_at) "
        "VALUES (:w, 'x', now(), now())"
    )
    assert await _state(db, sql, w=OTHER_WS) == "42501"
    assert await _state(db, sql, w=WS) is None
    assert await _state(db, "UPDATE contacts SET workspace_id = :w", w=OTHER_WS) == "42501"
    async with D.sessionmaker()() as s:
        await D.set_workspace(s, OTHER_WS)
        assert (await s.get(Lead, other)).full_name == "Their buyer"


async def test_links_cannot_cross_workspaces(db, other) -> None:  # noqa: ANN001
    """Foreign keys skip row policies, so knowing another client's id must not be enough."""
    sql = (
        "INSERT INTO notifications (id, kind, title, body, lead_id, created_at) "
        "VALUES (gen_random_uuid(), 'x', 'x', '', :l, now())"
    )
    assert await _state(db, sql, l=other) == "23503"


async def test_no_workspace_means_no_data(db, other) -> None:  # noqa: ANN001
    async with D.sessionmaker()() as s:
        await D.set_workspace(s, None)
        assert await s.scalar(text("SELECT count(*) FROM leads")) == 0
        assert await s.scalar(text("SELECT count(*) FROM workspaces")) == 0
        assert (
            await _state(
                s,
                "INSERT INTO contacts (full_name, created_at, updated_at) "
                "VALUES ('x', now(), now())",
            )
            is not None
        )


async def test_requests_without_a_workspace_fail_closed(db) -> None:  # noqa: ANN001
    """A request session ignores the ambient workspace: only authentication can set one."""
    gen = D.get_db()
    s = await anext(gen)
    assert D.workspace_of(db) == WS and D._workspace.get() == WS
    assert D.workspace_of(s) is None
    assert await s.scalar(text("SELECT count(*) FROM workspaces")) == 0
    await gen.aclose()


async def test_concurrent_sessions_keep_their_own_workspace(db, other) -> None:  # noqa: ANN001
    """The setting is per transaction, so pooled connections never carry a tenant over."""

    async def count(ws: uuid.UUID) -> set:
        async with D.sessionmaker()() as s:
            await D.set_workspace(s, ws)
            seen = set()
            for _ in range(5):
                seen |= set(await s.scalars(text("SELECT id FROM workspaces")))
                await s.commit()  # give the connection back between transactions
            return seen

    for ws, seen in zip(
        [WS, OTHER_WS] * 10,
        await asyncio.gather(*[count(w) for w in [WS, OTHER_WS] * 10]),
        strict=True,
    ):
        assert seen == {ws}


async def test_lookups_reveal_only_identifiers(db, other) -> None:  # noqa: ANN001
    async with D.sessionmaker()() as s:
        await D.set_workspace(s, None)
        assert await workspace.resolve_slug(s, "other-client") == OTHER_WS
        assert await workspace.resolve_slug(s, "nope") is None
        assert await workspace.memberships(s, "nobody@example.com") == []
        assert await workspace.resolve_token(s, "0" * 64) is None


async def test_audit_log_is_append_only(client, seeded) -> None:  # noqa: ANN001
    await login(client, ADMIN)
    assert await seeded.scalar(text("SELECT count(*) FROM audit_log")) > 0
    assert await _state(seeded, "UPDATE audit_log SET action = 'x'") == "42501"
    assert await _state(seeded, "DELETE FROM audit_log") == "42501"
    # The purge function cannot be talked into deleting recent entries.
    assert await seeded.scalar(text("SELECT estara_sys.purge_audit(1)")) == 0


# ---------------------------------------------------------------- staff-only confirmation


async def _requested(db) -> SiteVisit:  # noqa: ANN001
    prop = await db.scalar(select(Property).where(Property.property_code == "EST-IN-KOL-0033"))
    slot = (await visits.open_slots(db, prop.project, limit=1))[0]
    lead = Lead(full_name="Asha", phone="+971500000001", preferences=BuyerPreferences())
    db.add(lead)
    await db.flush()
    v = await visits.book(db, lead, prop, slot.id)
    await db.commit()
    return v


CONFIRM = (
    "UPDATE site_visits SET status = 'confirmed', confirmed_by_user_id = :u, "
    "confirmed_at = now() WHERE id = :v"
)


async def test_database_refuses_confirmation_without_staff(seeded) -> None:  # noqa: ANN001
    db = seeded
    v = await _requested(db)
    manager = await db.scalar(select(TeamMember).where(TeamMember.role == "manager"))
    # The AI, a webhook or the worker: no signed-in user, even when a name is supplied.
    assert await _state(db, CONFIRM, u=manager.id, v=v.id) == "42501"
    assert await _state(db, "UPDATE site_visits SET status = 'confirmed'") is not None
    assert await _state(db, "UPDATE site_visits SET status = 'completed'") == "42501"
    assert (
        await _state(db, "UPDATE site_visits SET confirmed_by_user_id = :u", u=manager.id)
        == "42501"
    )
    assert await _state(db, "UPDATE site_visits SET status = 'booked'") == "23514"

    # A viewer is signed in but may not confirm.
    viewer = TeamMember(email="v@x.test", full_name="V", role="viewer")
    db.add(viewer)
    await db.commit()
    await D.set_workspace(db, WS, user_id=viewer.id)
    assert await _state(db, CONFIRM, u=viewer.id, v=v.id) == "42501"

    # Staff cannot sign for a colleague, nor confirm without a name.
    await D.set_workspace(db, WS, user_id=manager.id)
    assert await _state(db, CONFIRM, u=viewer.id, v=v.id) == "42501"
    assert await _state(db, "UPDATE site_visits SET status = 'confirmed'") is not None
    # A made-up user id is nobody.
    await D.set_workspace(db, WS, user_id=uuid.uuid4())
    assert await _state(db, CONFIRM, u=manager.id, v=v.id) == "42501"

    await D.set_workspace(db, WS, user_id=manager.id)
    assert await _state(db, CONFIRM, u=manager.id, v=v.id) is None
    trail = list(await db.scalars(select(VisitStatusHistory).order_by(VisitStatusHistory.at)))
    assert [(t.from_status, t.to_status) for t in trail] == [
        (None, "requested"),
        ("requested", "confirmed"),
    ]
    assert trail[-1].user_id == manager.id
    who = await db.scalar(
        text("SELECT actor_label FROM audit_log WHERE action = 'visit.confirmed'")
    )
    assert who == manager.email

    # Once confirmed, only staff can move it.
    await D.set_workspace(db, WS)
    assert await _state(db, "UPDATE site_visits SET scheduled_at = now()") == "42501"


async def test_api_refuses_confirmation_without_the_right(client, seeded) -> None:  # noqa: ANN001
    v = await _requested(seeded)
    url, body = f"/api/visits/{v.id}", {"status": "confirmed"}
    assert (await client.patch(url, json=body)).status_code == 401
    from app.auth import hash_password

    seeded.add(
        TeamMember(
            email="viewer@estara-demo.com",
            full_name="V",
            role="viewer",
            password_hash=hash_password("Viewer-Password-1"),
        )
    )
    await seeded.commit()
    h = await login(client, ("viewer@estara-demo.com", "Viewer-Password-1"))
    assert (await client.patch(url, headers=h, json=body)).status_code == 403
    h = await login(client, AGENT)
    r = await client.patch(url, headers=h, json=body)
    assert r.status_code == 200 and r.json()["confirmed_by"] and r.json()["status"] == "confirmed"


async def test_slots_cannot_be_overbooked_in_the_database(seeded) -> None:  # noqa: ANN001
    v = await _requested(seeded)
    assert (
        await _state(
            seeded, "UPDATE visit_slots SET booked = capacity + 1 WHERE id = :s", s=v.slot_id
        )
        == "23514"
    )


# ---------------------------------------------------------------- secrets


def test_secrets_are_bound_to_workspace_and_purpose() -> None:
    a = secretbox.seal("gsk_example_secret_1234", WS, "llm-key")
    assert "example" not in a and a != secretbox.seal("gsk_example_secret_1234", WS, "llm-key")
    assert secretbox.open_(a, WS, "llm-key") == "gsk_example_secret_1234"
    for ws, purpose in ((OTHER_WS, "llm-key"), (WS, "integration:dograh:api_key"), (None, "x")):
        with pytest.raises(secretbox.SecretError):
            secretbox.open_(a, ws, purpose)
    broken = a[:-6] + ("AAAAAA" if not a.endswith("AAAAAA") else "BBBBBB")
    with pytest.raises(secretbox.SecretError):
        secretbox.open_(broken, WS, "llm-key")


def test_master_key_can_be_rotated(monkeypatch) -> None:  # noqa: ANN001
    from app.settings import get_settings

    old = secretbox.seal("value-to-keep", WS, "p")
    monkeypatch.setenv("SECRETS_ENCRYPTION_KEYS_OLD", "test-master-key-0123456789abcdef-0123456789")
    monkeypatch.setenv("SECRETS_ENCRYPTION_KEY", "a-new-master-key-0123456789abcdef-012345")
    get_settings.cache_clear()
    try:
        assert secretbox.open_(old, WS, "p") == "value-to-keep"
        new = secretbox.seal("value-to-keep", WS, "p")
        assert new.split(".")[1] == secretbox.current_key_id() != old.split(".")[1]
        monkeypatch.delenv("SECRETS_ENCRYPTION_KEYS_OLD")
        get_settings.cache_clear()
        with pytest.raises(secretbox.SecretError):
            secretbox.open_(old, WS, "p")
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


# ---------------------------------------------------------------- application shell


def _paths(routes) -> set[str]:  # noqa: ANN001
    out = set()
    for r in routes:
        if getattr(r, "original_router", None) is not None:
            out |= _paths(r.original_router.routes)
        elif hasattr(r, "path"):
            out.add(r.path)
    return out


def test_the_test_harness_is_never_mounted() -> None:
    paths = _paths(create_app().routes)
    assert "/api/dograh/tools/{name}" in paths and not any("_harness" in p for p in paths)


def test_production_refuses_unsafe_settings(monkeypatch) -> None:  # noqa: ANN001
    from app.settings import Settings

    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.delenv("SECRETS_ENCRYPTION_KEY")
    found = " ".join(Settings(_env_file=None).problems())
    for word in ("SECRETS_ENCRYPTION_KEY", "AUTH_MODE", "PUBLIC_BASE_URL", "CORS_ORIGINS"):
        assert word in found, word
    good = Settings(
        _env_file=None,
        environment="production",
        session_secret="x" * 40,
        secrets_encryption_key="y" * 40,
        auth_mode="supabase",
        supabase_url="https://abc.supabase.co",
        supabase_anon_key="sb_publishable_x",
        public_base_url="https://api.example.com",
        cors_origins="https://app.example.com",
        allow_private_provider_urls=False,
    )
    assert good.problems() == []


async def test_typed_secrets_never_come_back_in_errors(client, seeded) -> None:  # noqa: ANN001
    h = await login(client, ADMIN)
    r = await client.post(
        "/api/llm/keys",
        headers=h,
        json={"provider": "groq", "name": "", "secret": "gsk_very_secret_value"},
    )
    assert r.status_code == 422 and "gsk_very" not in r.text and "name" in r.json()["detail"]


async def test_an_empty_secret_in_the_settings_file_opens_nothing(client, monkeypatch) -> None:  # noqa: ANN001
    """Copied settings files have lines such as INTERNAL_SECRET= with no value."""
    from app.settings import Settings, get_settings

    monkeypatch.setenv("INTERNAL_SECRET", "")
    get_settings.cache_clear()
    try:
        for h in ({}, {"Authorization": "Bearer "}, {"Authorization": "Bearer x"}):
            assert (await client.post("/api/internal/work", headers=h)).status_code == 401
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
    s = Settings(
        _env_file=None, supabase_jwt_secret="", secrets_encryption_key="", environment="test"
    )
    assert not s.supabase_jwt_secret and not s.secrets_encryption_key
