"""ESTARA's setup against a real Dograh server. Skipped unless one is given:

    LIVE_DOGRAH_URL=http://localhost:8001 LIVE_DOGRAH_KEY=... pytest tests/test_live_dograh.py

It creates a credential, tools and one agent there, updates them in place, and reads them back.
It makes no phone call and needs no speech or language-model key. With LIVE_DOGRAH_MODELS=1 it
also creates the voice stack, which Dograh only accepts with real provider keys: put them in
DEEPGRAM_KEY, GROQ_KEY and GEMINI_KEY."""

import os

import pytest
from conftest import ADMIN, as_live, login
from test_llm_gateway import add

from app.dograh.client import Dograh
from app.providers import store
from app.settings import get_settings

URL, KEY = os.environ.get("LIVE_DOGRAH_URL"), os.environ.get("LIVE_DOGRAH_KEY")
MODELS = os.environ.get("LIVE_DOGRAH_MODELS") == "1"
pytestmark = pytest.mark.skipif(not (URL and KEY), reason="needs LIVE_DOGRAH_URL and KEY")


async def test_setup_against_a_real_dograh(client, seeded, owner, monkeypatch) -> None:  # noqa: ANN001
    await as_live(owner, seeded, transfer_number="+97144440000")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://estara.example.com")
    get_settings.cache_clear()
    try:
        h = await login(client, ADMIN)
        r = await client.put(
            "/api/integrations/dograh",
            headers=h,
            json={"values": {"base_url": URL, "api_key": KEY}},
        )
        assert r.json()["state"] == "connected", r.text
        if MODELS:
            env = os.environ.get
            await store.save(seeded, "deepgram", {}, {"api_key": env("DEEPGRAM_KEY", "-")}, "t")
            await store.save(seeded, "rumik", {"speaker": "aisha"}, {"api_key": "unused"}, "t")
            await add(seeded, "groq", env("GROQ_KEY", "-"))
            await add(seeded, "gemini", env("GEMINI_KEY", "-"))
        ids = []
        for _ in range(2):  # the second run must update, not duplicate
            r = await client.post(
                "/api/integrations/dograh/setup", headers=h, json={"with_models": MODELS}
            )
            assert r.status_code == 200, r.text
            assert r.json()["service"]["state"] == "healthy", r.json()["service"]
            ids.append(r.json()["workflow_id"])
        assert ids[0] == ids[1]
        api = Dograh(URL, KEY)
        tools = await api.call("GET", "/tools/?status=active")
        names = sorted(t["name"] for t in tools)
        assert len(names) == len(set(names)) == 10
        w = await api.workflow(ids[0])
        start = next(n for n in w["workflow_definition"]["nodes"] if n["type"] == "startCall")
        assert start["data"]["pre_call_fetch_url"].endswith("/api/dograh/pre-call")
        assert w["workflow_configurations"]["max_call_duration"] == 960
        # A new address is noticed, then repaired by running setup again.
        monkeypatch.setenv("PUBLIC_BASE_URL", "https://moved.example.com")
        get_settings.cache_clear()
        r = await client.post("/api/integrations/dograh/test", headers=h)
        assert r.json()["state"] == "degraded"
        r = await client.post(
            "/api/integrations/dograh/setup", headers=h, json={"with_models": MODELS}
        )
        assert r.json()["service"]["state"] == "healthy", r.text
        assert await store.load(seeded, "dograh")
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
