"""Check ESTARA's Dograh payloads against Dograh's own source code, without a running Dograh.

    git clone https://github.com/dograh-hq/dograh
    git clone https://github.com/dograh-hq/pipecat      # the version Dograh pins
    python scripts/check_dograh_contract.py --write bundle.json
    <python with Dograh's requirements> scripts/check_dograh_contract.py \\
        --read bundle.json --dograh dograh --pipecat pipecat

Two steps because the two projects pin different libraries. The first writes what ESTARA would
send; the second loads Dograh's request models, workflow checker and template renderer and
puts every payload through them. Use it before moving to a new Dograh version."""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from pathlib import Path


def write(path: str) -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    os.environ.setdefault("PUBLIC_BASE_URL", "https://estara.example.com")
    from app import workspace
    from app.db import workspace_context
    from app.dograh import contract, provision
    from app.voice import prompt

    ids = [str(uuid.UUID(int=i + 1)) for i in range(10)]
    url, cred = "https://estara.example.com", str(uuid.UUID(int=99))
    with workspace_context(uuid.UUID(int=5)):
        tools = [provision.tool_body(n, url, cred) for n in contract.TOOLS]
        for t in tools:
            t.pop("_spoken", None)
        out = {
            "tools": [*tools, provision.end_call_body(), provision.transfer_body()],
            "workflow": provision.workflow(url, cred, ids),
            "configurations": provision.configurations(str(uuid.UUID(int=77))),
            "models": provision.stack_spec(
                {"stt": ids[0], "llm": ids[1], "fallback": ids[2], "tts": ids[3]},
                {"primary": "llama-3.3-70b-versatile", "fallback": "gemini-3.8-flash"},
                language="multi",
                voice="aisha",
            ),
            "greeting": prompt.first_message(),
            "company": workspace.company_name(),
        }
    Path(path).write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(f"wrote {path}")


def read(path: str, dograh: str, pipecat: str) -> int:
    for k, v in (
        ("DATABASE_URL", "postgresql+asyncpg://x:x@localhost/x"),
        ("REDIS_URL", "redis://localhost"),
    ):
        os.environ.setdefault(k, v)
    sys.path[:0] = [str(Path(dograh).resolve()), str(Path(pipecat).resolve() / "src")]
    b, bad = json.loads(Path(path).read_text(encoding="utf-8")), 0

    def step(name: str, fn) -> None:  # noqa: ANN001
        nonlocal bad
        try:
            print("PASS", name, fn() or "")
        except Exception as exc:
            bad += 1
            print("FAIL", name, f"{type(exc).__name__}: {str(exc)[:1500]}")

    def tools() -> str:
        from api.schemas.tool import CreateToolRequest

        for t in b["tools"]:
            CreateToolRequest.model_validate(t)
        return f"({len(b['tools'])})"

    def flow() -> None:
        from api.services.workflow.dto import ReactFlowDTO

        ReactFlowDTO.model_validate(b["workflow"])

    def graph() -> None:
        from api.services.workflow.dto import ReactFlowDTO
        from api.services.workflow.workflow_graph import WorkflowGraph

        WorkflowGraph(ReactFlowDTO.model_validate(b["workflow"]))

    def conf() -> None:
        from api.schemas.workflow_configurations import WorkflowConfigurationDefaults

        c = WorkflowConfigurationDefaults.model_validate(b["configurations"])
        assert c.max_call_duration == b["configurations"]["max_call_duration"]

    def models() -> None:
        from api.schemas import model_connections as m

        m.NamedModelConfigurationCreate.model_validate(
            {"name": "ESTARA voice stack", "configuration": b["models"]}
        )

    def templates() -> None:
        from api.utils.template_renderer import render_template

        start = b["workflow"]["nodes"][0]["data"]
        assert render_template(start["greeting"], {}) == b["greeting"], "fallback greeting"
        said = render_template(start["greeting"], {"estara_greeting": "Hi from the lookup"})
        assert said == "Hi from the lookup", said
        ctx = {
            "workflow_run_id": 501,
            "workflow_id": 7,
            "initial_context": {"caller_number": "+971501234567"},
            "gathered_context": {"call_status": "user_hangup"},
            "cost_info": {"call_duration_seconds": 61},
            "transcript_url": "https://d/x",
        }
        out = render_template(b["workflow"]["nodes"][1]["data"]["payload_template"], ctx)
        assert str(out["call_id"]) == "501" and str(out["duration"]) == "61", out
        assert out["caller_number"] == "+971501234567", out

    for name, fn in (
        ("tools are valid", tools),
        ("workflow is valid", flow),
        ("workflow graph builds", graph),
        ("call limits are accepted", conf),
        ("model setup is valid", models),
        ("templates render", templates),
    ):
        step(name, fn)
    return 1 if bad else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--write")
    ap.add_argument("--read")
    ap.add_argument("--dograh")
    ap.add_argument("--pipecat")
    a = ap.parse_args()
    if a.write:
        write(a.write)
    elif a.read and a.dograh and a.pipecat:
        raise SystemExit(read(a.read, a.dograh, a.pipecat))
    else:
        ap.error("use --write FILE, or --read FILE --dograh DIR --pipecat DIR")
