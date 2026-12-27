"""Building the ESTARA agent inside the client's Dograh: a credential, the eight tools, a
transfer and an end-call tool, the model setup, and one workflow with the pre-call fetch and
completion webhook.

Payload shapes follow Dograh's own schemas (api/schemas/tool.py, model_connections.py,
workflow_configurations.py and api/services/workflow/dto.py, commit c2555ac, December 2026).
Running it again updates the same objects. Everything it needs can also be downloaded as a
file (bundle()) and entered by hand."""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app import tokens, workspace
from app.dograh import contract, policy
from app.dograh.client import Dograh, DograhError
from app.llm import catalog
from app.providers import store
from app.settings import get_settings
from app.voice import prompt

CREDENTIAL, PREFIX = "ESTARA", "ESTARA "
SAFETY_SECONDS = 60  # Dograh's hard stop sits after ESTARA's own polite close


class ProvisionError(RuntimeError):
    pass


def base_url() -> str:
    url = get_settings().public_base_url
    if not url:
        raise ProvisionError(
            "PUBLIC_BASE_URL is not set: Dograh needs an address where it can reach this server"
        )
    return url


def tool_body(name: str, url: str, credential: str | None) -> dict[str, Any]:
    _model, description, spoken = contract.TOOLS[name]
    config: dict[str, Any] = {
        "method": "POST",
        "url": f"{url}/api/dograh/tools/{name}",
        "parameters": contract.parameters(name),
        "preset_parameters": [
            {
                "name": "call_id",
                "type": "string",
                "value_template": "{{initial_context.workflow_run_id}}",
                "required": True,
            },
            {
                "name": "caller_number",
                "type": "string",
                "value_template": "{{initial_context.caller_number}}",
                "required": False,
            },
        ],
        "timeout_ms": int((get_settings().tool_timeout_seconds + 1.5) * 1000),
    }
    if credential:
        config["credential_uuid"] = credential
    return {
        "name": name,
        "description": description,
        "category": "http_api",
        "definition": {
            "schema_version": 1,
            "type": "http_api",
            "config": config,
        },
    } | ({"_spoken": spoken} if spoken else {})


def end_call_body() -> dict[str, Any]:
    return {
        "name": "end_call",
        "description": "End the call after saying goodbye.",
        "category": "end_call",
        "definition": {"schema_version": 1, "type": "end_call", "config": {"endCallReason": True}},
    }


def transfer_body() -> dict[str, Any]:
    return {
        "name": "transfer_to_sales",
        "description": "Connect the caller to the sales team. Use only when "
        "create_callback_task returned transfer_allowed true.",
        "category": "transfer_call",
        "definition": {
            "schema_version": 1,
            "type": "transfer_call",
            "config": {
                "destination_source": "static",
                "destination": "{{initial_context.transfer_number}}",
                "timeout": 30,
                "call_disposition": "transferred",
            },
        },
    }


COMPLETED = {
    "event": "call_completed",
    "call_id": "{{workflow_run_id}}",
    "workflow_id": "{{workflow_id}}",
    "call_time": "{{call_time}}",
    "duration": "{{cost_info.call_duration_seconds}}",
    "call_status": "{{gathered_context.call_status}}",
    "disposition": "{{gathered_context.call_disposition}}",
    "caller_number": "{{initial_context.caller_number}}",
    "called_number": "{{initial_context.called_number}}",
    "transcript_url": "{{transcript_url}}",
    "recording_url": "{{recording_url}}",
}


def workflow(url: str, credential: str | None, tool_ids: list[str]) -> dict[str, Any]:
    start = {
        "id": "estara-start",
        "type": "startCall",
        "position": {"x": 0, "y": 0},
        "data": {
            "name": "Property enquiry",
            "prompt": prompt.system_prompt(),
            "greeting_type": "text",
            # The fallback after the bar is spoken if the pre-call fetch did not answer, so the
            # AI disclosure is never skipped.
            "greeting": "{{estara_greeting | " + _plain(prompt.first_message()) + "}}",
            # The disclosure is heard in full; after it the caller can interrupt at any time.
            "allow_greeting_interrupt": False,
            "allow_interrupt": True,
            "tool_uuids": tool_ids,
            "pre_call_fetch_mode": "always",
            "pre_call_fetch_method": "POST",
            "pre_call_fetch_url": f"{url}/api/dograh/pre-call",
        },
    }
    done = {
        "id": "estara-completed",
        "type": "webhook",
        "position": {"x": 420, "y": 0},
        "data": {
            "name": "Report to ESTARA",
            "enabled": True,
            "http_method": "POST",
            "endpoint_url": f"{url}/api/dograh/call-completed",
            "payload_template": COMPLETED,
        },
    }
    if credential:
        start["data"]["pre_call_fetch_credential_uuid"] = credential
        done["data"]["credential_uuid"] = credential
    return {"nodes": [start, done], "edges": []}


def _plain(text: str) -> str:
    """A template fallback cannot hold the characters that structure a template."""
    return text.replace("|", ",").replace("{", "(").replace("}", ")")


def configurations(model_configuration: str | None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "max_call_duration": get_settings().max_call_seconds + SAFETY_SECONDS,
        "max_user_idle_timeout": 12.0,
    }
    if model_configuration:
        out["model_configuration_override"] = {"model_configuration_uuid": model_configuration}
    return out


# ---------------------------------------------------------------- models (STT, LLM, TTS)


def stack_spec(
    uuids: dict[str, str], models: dict[str, str], *, language: str, voice: str
) -> dict[str, Any]:
    fallback = {
        "provider_connection_uuid": uuids["fallback"],
        "settings": {"model": models["fallback"]},
    }
    return {
        "version": 3,
        "mode": "pipeline",
        "stt": {
            "provider_connection_uuid": uuids["stt"],
            "settings": {"model": "nova-3-general", "language": language},
        },
        "llm": {
            "provider_connection_uuid": uuids["llm"],
            "settings": {"model": models["primary"], "temperature": 0.2},
        },
        "llm_fallback": {
            "version": 1,
            "rules": [
                {"condition": {"type": "error"}, "target": fallback},
                {"condition": {"type": "no_output", "after_ms": 2500}, "target": fallback},
            ],
        },
        "tts": {
            "provider_connection_uuid": uuids["tts"],
            "settings": {"model": "mulberry", "voice": voice},
        },
    }


async def model_setup(db: AsyncSession, api: Dograh, tts_token: str) -> dict[str, Any]:
    """Create the locked voice stack as a named configuration in Dograh, from the keys saved
    in ESTARA: Deepgram Nova-3, Groq with Gemini as fallback, and Rumik Mulberry through the
    bridge (Dograh has no Rumik provider of its own)."""
    from sqlalchemy import select

    from app import secretbox
    from app.db import workspace_of
    from app.models import LlmKey

    async def first(provider: str) -> str | None:
        k = await db.scalar(
            select(LlmKey)
            .where(
                LlmKey.provider == provider,
                LlmKey.enabled.is_(True),
                LlmKey.revoked_at.is_(None),
            )
            .order_by(LlmKey.priority, LlmKey.created_at)
            .limit(1)
        )
        return secretbox.open_(k.secret_enc, workspace_of(db), "llm-key") if k else None

    deepgram = await store.load(db, "deepgram")
    rumik = await store.load(db, "rumik")
    groq, gemini = await first("groq"), await first("gemini")
    missing = [
        n
        for n, ok in (
            ("Deepgram", deepgram and deepgram.get("api_key")),
            ("Rumik", rumik and rumik.get("api_key")),
            ("a Groq key", groq),
            ("a Gemini key", gemini),
        )
        if not ok
    ]
    if missing:
        raise ProvisionError("Connect these first: " + ", ".join(missing))
    routing = await _voice_models(db)
    have = {
        c["name"]: c for c in await api.call("GET", "/model-connections/provider-connections") or []
    }

    async def connect(name: str, provider: str, key: str, extra: dict[str, Any]) -> str:
        body = {
            "name": PREFIX + name,
            "provider": provider,
            "credentials": {"api_key": key},
            "connection_settings": extra,
        }
        old = have.get(body["name"])
        if old:
            await api.call(
                "PATCH",
                f"/model-connections/provider-connections/{old['uuid']}",
                {"credentials": body["credentials"], "connection_settings": extra},
            )
            return old["uuid"]
        return (await api.call("POST", "/model-connections/provider-connections", body))["uuid"]

    stt = await connect("Deepgram", "deepgram", deepgram["api_key"], {})
    llm = await connect("Groq", "groq", groq, {})
    back = await connect("Gemini", "google", gemini, {})
    tts = await connect(
        "Rumik voice", "speaches", tts_token, {"base_url": f"{base_url()}/api/voice/tts/v1"}
    )
    spec = stack_spec(
        {"stt": stt, "llm": llm, "fallback": back, "tts": tts},
        routing,
        language=deepgram.get("language") or "multi",
        voice=rumik.get("speaker") or "estara",
    )
    name = PREFIX + "voice stack"
    saved = await api.call("GET", "/model-connections/model-configurations") or []
    old = next((c for c in saved if c["name"] == name), None)
    if old:
        done = await api.call(
            "PATCH",
            f"/model-connections/model-configurations/{old['uuid']}",
            {"configuration": spec},
        )
    else:
        done = await api.call(
            "POST", "/model-connections/model-configurations", {"name": name, "configuration": spec}
        )
    return {"uuid": done["uuid"], "models": routing}


async def _voice_models(db: AsyncSession) -> dict[str, str]:
    """The first Groq and first Gemini model in the approved routing (the locked pair unless
    an administrator approved a change)."""
    from app.models import Setting

    row = await db.get(Setting, "llm_routing")
    routes = ((row.value or {}).get("routes") if row else None) or catalog.DEFAULT_ROUTES
    pick = {r["provider"]: r["model"] for r in reversed(routes)}
    return {
        "primary": pick.get("groq", catalog.LOCKED_PRIMARY["model"]),
        "fallback": pick.get("gemini", catalog.LOCKED_FALLBACK["model"]),
    }


# ---------------------------------------------------------------- run it


async def provision(
    db: AsyncSession, api: Dograh, actor: str, *, with_models: bool = True
) -> dict[str, Any]:
    """Create or update everything. A new ESTARA token is made each time, so running this is
    also how the token is rotated: the old one stops when the new one is in place."""
    url = base_url()
    steps: list[dict[str, Any]] = []
    saved = await store.load(db, "dograh") or {}

    def did(name: str, detail: str = "") -> None:
        steps.append({"step": name, "ok": True, "detail": detail})

    models = None
    if with_models:
        tts_token = await tokens.issue(db, "tts", actor)
        models = await model_setup(db, api, tts_token)
        did("Voice models", f"{models['models']['primary']}, then {models['models']['fallback']}")

    token = await tokens.issue(db, "dograh", actor)
    body = {
        "name": CREDENTIAL,
        "description": "Lets the ESTARA agent call this company's ESTARA server",
        "credential_type": "bearer_token",
        "credential_data": {"token": token},
    }
    creds = await api.call("GET", "/credentials/") or []
    old = next((c for c in creds if c["name"] == CREDENTIAL), None)
    if old:
        await api.call("PUT", f"/credentials/{old['uuid']}", body)
        credential = old["uuid"]
    else:
        credential = (await api.call("POST", "/credentials/", body))["uuid"]
    did("Credential")

    existing = {t["name"]: t for t in await api.call("GET", "/tools/?status=active") or []}
    wanted = [tool_body(n, url, credential) for n in contract.TOOLS] + [end_call_body()]
    if workspace.transfer_number():
        wanted.append(transfer_body())
    ids = []
    for t in wanted:
        t.pop("_spoken", None)
        old = existing.get(t["name"])
        if old:
            await api.call(
                "PUT",
                f"/tools/{old['tool_uuid']}",
                {k: t[k] for k in ("name", "description", "definition")},
            )
            ids.append(old["tool_uuid"])
        else:
            ids.append((await api.call("POST", "/tools/", t))["tool_uuid"])
    did("Tools", f"{len(ids)} tools")

    definition = workflow(url, credential, ids)
    conf = configurations(models["uuid"] if models else saved.get("model_configuration"))
    name = f"{PREFIX}{workspace.company_name()}"
    wid = saved.get("workflow_id")
    if wid:
        try:
            await api.workflow(wid)
        except DograhError as exc:
            if exc.status != 404:
                raise
            wid = None
    if not wid:
        made = await api.call(
            "POST",
            "/workflow/create/definition",
            {"name": name, "workflow_definition": definition},
        )
        wid = str(made["id"])
    await api.call(
        "PUT",
        f"/workflow/{wid}",
        {"name": name, "workflow_definition": definition, "workflow_configurations": conf},
    )
    await api.call(
        "POST",
        f"/workflow/{wid}/publish",
        {"version_name": prompt.PROMPT_VERSION, "change_description": f"Published by {actor}"},
    )
    did("Agent", f"Workflow {wid} published")
    await store.save(
        db,
        "dograh",
        {"workflow_id": wid} | ({"model_configuration": models["uuid"]} if models else {}),
        {},
        actor,
    )
    return {
        "ok": True,
        "workflow_id": wid,
        "steps": steps,
        "next": "In Dograh, open Telephony, add your number and choose this agent for inbound "
        "calls. Then make a test call.",
    }


async def verify(db: AsyncSession, api: Dograh) -> dict[str, Any]:
    """Read Dograh back and compare with what this server expects."""
    saved = await store.load(db, "dograh") or {}
    wid = saved.get("workflow_id")
    if not wid:
        return {"ok": False, "checks": [_check("Agent published", False, "Not set up yet")]}
    url, checks = base_url(), []
    w = await api.workflow(wid)
    nodes = {n["type"]: n for n in (w.get("workflow_definition") or {}).get("nodes", [])}
    start = (nodes.get("startCall") or {}).get("data") or {}
    hook = (nodes.get("webhook") or {}).get("data") or {}
    checks.append(
        _check(
            "Current instructions",
            prompt.PROMPT_VERSION in str(start.get("prompt")),
            f"Expected {prompt.PROMPT_VERSION}. Set up again to update.",
        )
    )
    checks.append(
        _check(
            "Pre-call lookup",
            start.get("pre_call_fetch_url") == f"{url}/api/dograh/pre-call",
            "Points at a different address: did your tunnel address change?",
        )
    )
    checks.append(
        _check(
            "Completion report",
            hook.get("endpoint_url") == f"{url}/api/dograh/call-completed",
            "Points at a different address: did your tunnel address change?",
        )
    )
    tools = {t["name"]: t for t in await api.call("GET", "/tools/?status=active") or []}
    attached = set(start.get("tool_uuids") or [])
    bad = []
    for n in contract.TOOLS:
        t = tools.get(n)
        conf = ((t or {}).get("definition") or {}).get("config") or {}
        expected = tool_body(n, url, None)["definition"]["config"]
        if (
            t is None
            or t["tool_uuid"] not in attached
            or conf.get("url") != expected["url"]
            or {p["name"] for p in conf.get("parameters") or []}
            != {p["name"] for p in expected["parameters"]}
        ):
            bad.append(n)
    checks.append(_check("All eight tools", not bad, "Missing or out of date: " + ", ".join(bad)))
    limit = (w.get("workflow_configurations") or {}).get("max_call_duration") or 300
    checks.append(
        _check(
            "15-minute calls",
            limit >= get_settings().max_call_seconds,
            f"Dograh would cut calls at {limit} seconds",
        )
    )
    return {"ok": all(c["ok"] for c in checks), "checks": checks}


def _check(name: str, ok: bool, problem: str) -> dict[str, Any]:
    return {"name": name, "ok": ok, "detail": "OK" if ok else problem}


def bundle() -> dict[str, Any]:
    """Everything above as one file without secrets, for setting Dograh up by hand."""
    url = get_settings().public_base_url or "https://YOUR-ESTARA-ADDRESS"
    return {
        "prompt_version": prompt.PROMPT_VERSION,
        "credential": {
            "name": CREDENTIAL,
            "type": "bearer_token",
            "token": "Create one in ESTARA: Integrations > Dograh > New access token",
        },
        "tools": [
            {k: v for k, v in tool_body(n, url, None).items() if k != "_spoken"}
            for n in contract.TOOLS
        ]
        + [end_call_body(), transfer_body()],
        "workflow": workflow(url, None, ["<uuid of each tool above>"]),
        "workflow_configurations": configurations(None),
        "call_policy": policy.rules(),
    }
