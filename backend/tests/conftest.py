"""Test setup: a real PostgreSQL database, migrated once by its owner and wiped between tests.
The application under test always connects as the restricted role estara_app, so every test
also runs under forced Row Level Security. Uses a one-market slice of the dataset for speed."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "dataset" / "ESTARA_DEMO_DATA"
_slice = Path(tempfile.mkdtemp(prefix="estara-data-"))
(_slice / "properties_india").mkdir()
shutil.copy(DATA / "properties_india" / "properties_kolkata.json", _slice / "properties_india")
(_slice / "nearby_places").mkdir()
_places = json.loads((DATA / "nearby_places" / "nearby_places.json").read_text(encoding="utf-8"))
_places["places"] = [p for p in _places["places"] if p["city"] in ("Kolkata", "Howrah")]
_places["count"] = len(_places["places"])
(_slice / "nearby_places" / "nearby_places.json").write_text(json.dumps(_places), encoding="utf-8")

OWNER_DB = os.environ.get(
    "TEST_OWNER_URL", "postgresql+psycopg://estara:estara@localhost:5432/estara_test"
)
TEST_DB = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+psycopg://estara_app:estara_app@localhost:5432/estara_test"
)
STORAGE = tempfile.mkdtemp(prefix="estara-storage-")
os.environ.update(
    {
        "ENVIRONMENT": "test",
        "DATABASE_URL": TEST_DB,
        "MIGRATION_DATABASE_URL": OWNER_DB,
        "AUTH_MODE": "local",
        "MFA_REQUIRED_ROLES": "",
        "SECRETS_ENCRYPTION_KEY": "test-master-key-0123456789abcdef-0123456789",
        "STORAGE_BACKEND": "local",
        "STORAGE_DIR": STORAGE,
        "ALLOW_PRIVATE_PROVIDER_URLS": "true",
        "DEMO_MODE": "true",
        "SESSION_SECRET": "test-session-secret-0123456789abcdef-xyz",
        "INTERNAL_SECRET": "test-internal-secret",
        "DATASET_DIR": str(_slice),
        "CORS_ORIGINS": "http://localhost:3000",
        "SEED_ADMIN_PASSWORD": "Owner-Password-123",
        "DEMO_PASSWORD": "Demo-Password-123",
        "PUBLIC_BASE_URL": "",
    }
)

import pytest  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app import db as dbmod  # noqa: E402
from app import provision, workspace  # noqa: E402
from app.main import create_app  # noqa: E402

ADMIN = ("owner@estara-demo.com", "Owner-Password-123")
MANAGER = ("manager@estara-demo.com", "Demo-Password-123")
AGENT = ("agent@estara-demo.com", "Demo-Password-123")


WS = uuid.UUID("11111111-1111-4111-8111-111111111111")
OTHER_WS = uuid.UUID("22222222-2222-4222-8222-222222222222")


@pytest.fixture(scope="session")
def migrated() -> str:
    provision.migrate()
    return TEST_DB


@pytest.fixture(scope="session")
async def owner(migrated: str):  # noqa: ANN201
    """The database owner: only for setting up and wiping, never handed to the app."""
    eng = dbmod.make_engine(OWNER_DB)
    async with dbmod.async_sessionmaker(eng)() as s:
        await provision.prepare_roles(s)
        await s.commit()
    yield eng
    await eng.dispose()


@pytest.fixture(scope="session")
async def engine(owner):  # noqa: ANN001, ANN201
    eng = dbmod.make_engine(TEST_DB)
    dbmod.set_engine(eng)
    yield eng
    await eng.dispose()


async def make_workspace(owner, ws: uuid.UUID, slug: str, *, demo: bool) -> None:  # noqa: ANN001
    async with owner.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO workspaces (id, slug, company_name, agent_name, market, timezone, "
                "status, is_demo, settings, created_at, updated_at) VALUES (:id, :slug, "
                "'Estara Realty', 'Tara', 'AE', 'Asia/Dubai', 'active', :demo, '{}', now(), now())"
            ),
            {"id": ws, "slug": slug, "demo": demo},
        )


@pytest.fixture
async def db(engine, owner):  # noqa: ANN001, ANN201
    async with owner.begin() as conn:
        await conn.execute(text("TRUNCATE workspaces CASCADE"))
    await make_workspace(owner, WS, "demo", demo=True)
    from app.properties.engine import reset_medians
    from app.rag import embeddings, retrieval
    from app.sim import engine as sim

    reset_medians()
    embeddings.reset_cache()
    retrieval._place_words.clear()
    sim._places.clear()
    async with dbmod.sessionmaker()() as session:
        await workspace.use(session, WS)
        with dbmod.workspace_context(WS):
            yield session


@pytest.fixture
async def seeded(db):  # noqa: ANN001, ANN201
    """Sign-ins, FAQs and the Kolkata dataset slice (no CRM history)."""
    from app.demo import seed

    await seed.seed_all(db, crm_history=False)
    return db


async def as_live(owner, db, **settings) -> None:  # noqa: ANN001, ANN003
    """Turn the seeded demo workspace into a client's, with these settings."""
    async with owner.begin() as conn:
        await conn.execute(
            text("UPDATE workspaces SET is_demo = false, settings = CAST(:s AS jsonb)"),
            {"s": json.dumps(settings)},
        )
    await db.commit()
    db.expire_all()
    await workspace.use(db, WS)


@pytest.fixture
async def client(engine):  # noqa: ANN001, ANN201
    from app.auth import _attempts
    from app.routers.public import _hits
    from app.voice.runtime import _rate

    _attempts.clear()
    _hits.clear()
    _rate.clear()
    app = create_app()
    from app.voice import harness

    app.include_router(harness.router(WS))  # the internal tools, for engine tests only

    async def as_served(scope, receive, send) -> None:  # noqa: ANN001
        """The fixtures run inside a workspace; a real request starts without one."""
        with dbmod.workspace_context(None):
            await app(scope, receive, send)

    async with AsyncClient(transport=ASGITransport(app=as_served), base_url="http://test") as c:
        c.app = app  # type: ignore[attr-defined]
        yield c


async def login(client: AsyncClient, who: tuple[str, str]) -> dict[str, str]:
    r = await client.post("/api/auth/login", json={"email": who[0], "password": who[1]})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def tool_message(call_id: str, *calls: tuple[str, str, dict], number: str | None = None) -> dict:
    call = {"id": call_id, "type": "inboundPhoneCall" if number else "webCall"}
    if number:
        call["customer"] = {"number": number}
    return {
        "message": {
            "type": "tool-calls",
            "call": call,
            "toolCallList": [
                {"id": cid, "type": "function", "function": {"name": name, "arguments": args}}
                for cid, name, args in calls
            ],
        }
    }
