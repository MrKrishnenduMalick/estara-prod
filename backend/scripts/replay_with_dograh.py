"""One whole call, made by Dograh's own code against a running ESTARA, without a telephone,
speech or language model: the pre-call lookup, tool calls, a saved run with a transcript, and
the completion webhook with Dograh's signing and retry code.

Run it with Dograh's Python environment and its .env, after "Set up the agent" in ESTARA:

    python scripts/replay_with_dograh.py --dograh DIR --workflow ID --org ID

It writes one call to both systems, so use test servers."""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import UTC, datetime, timedelta


async def main(workflow_id: int, org: int) -> None:
    from api.db import db_client
    from api.services.pipecat.pre_call_fetch import execute_pre_call_fetch_result
    from api.services.workflow.dto import ReactFlowDTO
    from api.services.workflow.tools.custom_tool import execute_http_tool
    from api.tasks.run_integrations import _build_render_context, _build_webhook_payload
    from api.utils.template_renderer import render_template

    w = await db_client.get_workflow(workflow_id, organization_id=org)
    flow = ReactFlowDTO.model_validate(w.released_definition.workflow_json)
    start = next(n for n in flow.nodes if n.type == "startCall")
    hook = next(n for n in flow.nodes if n.type == "webhook")
    run_id = int(datetime.now(UTC).timestamp()) % 1_000_000_000
    ctx = {"caller_number": "+971501112233", "called_number": "+97140000000"}

    fetched = await execute_pre_call_fetch_result(
        url=start.data.pre_call_fetch_url,
        credential_uuid=start.data.pre_call_fetch_credential_uuid,
        call_context_vars=ctx,
        workflow_id=workflow_id,
        organization_id=org,
        workflow_run_id=run_id,
        method=start.data.pre_call_fetch_method,
    )
    ctx |= fetched.initial_context | {"workflow_run_id": run_id}
    print("greeting:", render_template(start.data.greeting, ctx)[:120])
    tools = {
        t.name: t
        for t in await db_client.get_tools_for_organization(org, status="active")
        if t.tool_uuid in start.data.tool_uuids
    }

    async def use(name: str, /, **args: object) -> dict:
        t = datetime.now(UTC)
        r = await execute_http_tool(
            tools[name], args, call_context_vars=ctx, organization_id=org
        )
        ms = (datetime.now(UTC) - t).total_seconds() * 1000
        body = r.get("data") or r.get("response") or r
        print(f"{name}: {body.get('status')} ({ms:.0f} ms)", "" if body.get("status") else r)
        return body

    lead = await use("create_or_update_lead", name="Replay Test", bedrooms=3, city="Abu Dhabi")
    found = await use(
        "search_units", city="Abu Dhabi", bedrooms=3, budget="2.6 million", budget_type="maximum"
    )
    unit = found["units"][0]["unit_id"]
    await use("get_project_info", project_id=unit)
    slots = await use("get_visit_slots", project_id=unit)
    await use("log_concern", text="Price is high", exact_words="the price is high")
    v = await use("request_site_visit", unit_id=unit, slot_id=slots["slots"][0]["slot_id"])
    again = await use("request_site_visit", unit_id=unit, slot_id=slots["slots"][0]["slot_id"])
    assert again.get("repeated"), "a repeated booking was not recognised"
    await use("create_callback_task", reason="Wants a person", want_transfer=False)
    await use("schedule_followup", date="in two weeks")
    assert lead and v["confirmed"] is False

    class Run:  # the fields Dograh reads from a finished run
        id, name, campaign_id, workflow = run_id, "replay", None, w
        created_at = datetime.now(UTC) - timedelta(minutes=3)
        initial_context, extra, annotations = ctx, {}, {}
        gathered_context = {"call_status": "user_hangup", "call_disposition": "user_hangup"}
        usage_info = {"call_duration_seconds": 181}
        recording_url = transcript_url = None

    Run.workflow_id = workflow_id
    payload = _build_webhook_payload(hook.data, _build_render_context(Run, None))  # type: ignore[arg-type]
    credential = await db_client.get_credential_by_uuid(hook.data.credential_uuid, org)
    import httpx
    from api.utils.credential_auth import build_auth_header

    async with httpx.AsyncClient(timeout=30, trust_env=False) as http:
        for _ in range(2):  # Dograh repeats a delivery it is unsure about
            r = await http.post(
                hook.data.endpoint_url, json=payload, headers=build_auth_header(credential)
            )
            print("webhook:", r.status_code, r.text)
    print("run:", run_id)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--dograh", required=True)
    ap.add_argument("--workflow", type=int, required=True)
    ap.add_argument("--org", type=int, default=1)
    a = ap.parse_args()
    sys.path.insert(0, a.dograh)
    asyncio.run(main(a.workflow, a.org))
