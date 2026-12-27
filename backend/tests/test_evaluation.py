"""The ESTARA evaluation suite (evals/estara_eval.json) plus injected tool failures.

Run alone and write docs/EVALUATION_REPORT.md:  python scripts/run_evaluation.py
(it sets ESTARA_EVAL_WRITE=1 and runs this file)."""

import json
import os
import time
from pathlib import Path

import httpx
import pytest
from conftest import tool_message
from sqlalchemy import func, select

from app.evals import runner
from app.models import FollowUp
from app.settings import get_settings

ROOT = Path(__file__).resolve().parents[2]
THRESHOLDS = {
    "factual_accuracy_answers": 1.0,  # every answer fully supported by the records
    "validator_accuracy": 1.0,
    "decision_accuracy_checks": 0.95,
    "tool_execution": 1.0,
    "tool_failure_handling": 1.0,
}


async def _failure_cases(client, db, monkeypatch) -> list[dict]:  # noqa: ANN001
    out = []

    def case(cid: str, passed: bool, detail: str) -> None:
        out.append({"id": cid, "passed": bool(passed), "detail": detail})

    async def call(
        name: str,
        args: dict,
        call_id: str = "fail-1",
        tid: str | None = None,
        headers: dict | None = None,
    ) -> httpx.Response:
        return await client.post(
            "/_harness/tools",
            json=tool_message(call_id, (tid or f"{name}-{time.time_ns()}", name, args)),
        )

    def result(r: httpx.Response) -> dict:
        return json.loads(r.json()["results"][0]["result"])

    r = await call("delete_all_leads", {})
    case(
        "unknown tool",
        r.status_code == 200 and result(r)["status"] == "error",
        f"HTTP {r.status_code}, {result(r).get('message')}",
    )
    r = await call("search_properties", {"bedrooms": "three"})
    case(
        "argument of the wrong type",
        result(r)["status"] == "invalid_arguments",
        f"{result(r).get('errors')}",
    )
    r = await call("analyze_buyer_turn", {})
    case(
        "required argument missing",
        result(r)["status"] == "invalid_arguments",
        f"{result(r).get('errors')}",
    )

    from app.voice import tools as T

    original = T.HANDLERS["get_faq_answer"]

    async def broken(ctx, a):  # noqa: ANN001, ANN202
        raise RuntimeError("database went away")

    monkeypatch.setitem(T.HANDLERS, "get_faq_answer", broken)
    r = await call("get_faq_answer", {"question": "documents"})
    monkeypatch.setitem(T.HANDLERS, "get_faq_answer", original)
    after = await call("get_faq_answer", {"question": "What documents do I need to book?"})
    res = result(r)
    case(
        "tool raises an exception",
        r.status_code == 200
        and res["status"] == "error"
        and "callback" in res["instruction"]
        and "database" not in json.dumps(res)
        and result(after)["status"] == "ok",
        "safe error returned, no internal detail, next call works",
    )

    r = await client.post(
        "/_harness/tools", headers={"Content-Type": "application/json"}, content=b"{not json"
    )
    case("malformed request body", r.status_code == 400, f"HTTP {r.status_code}")

    before = await db.scalar(select(func.count()).select_from(FollowUp))
    for _ in range(2):  # the same call id again
        await call(
            "request_callback",
            {"preferred_time": "evening", "phone": "+919800001111"},
            call_id="fail-dup",
            tid="same-id",
        )
    db.expire_all()
    made = await db.scalar(select(func.count()).select_from(FollowUp)) - before
    case("retried tool call (same id)", made == 1, f"{made} follow-up(s) created")

    monkeypatch.setenv("TOOL_CALLS_PER_MINUTE", "5")
    get_settings.cache_clear()
    statuses = [
        result(await call("get_faq_answer", {"question": "documents"}, call_id="fail-loop")).get(
            "status"
        )
        for _ in range(6)
    ]
    monkeypatch.delenv("TOOL_CALLS_PER_MINUTE")
    get_settings.cache_clear()
    case(
        "model stuck in a tool loop",
        statuses[-1] == "error" and statuses[0] == "ok",
        f"statuses {statuses}",
    )

    return out


async def test_evaluation_suite(client, seeded, monkeypatch) -> None:  # noqa: ANN001
    turns, tools = await runner.run_conversations(client, seeded)
    validation = await runner.run_validation(seeded)
    failures = await _failure_cases(client, seeded, monkeypatch)
    summary = runner.summarise(turns, tools, validation, failures)
    if os.environ.get("ESTARA_EVAL_WRITE"):
        when = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())
        (ROOT / "docs" / "EVALUATION_REPORT.md").write_text(
            runner.markdown(summary, failures, when), encoding="utf-8"
        )
        (ROOT / "backend" / "evals" / "results.json").write_text(
            json.dumps(summary | {"generated": when}, indent=1, ensure_ascii=False),
            encoding="utf-8",
        )
    problems = []
    for key, minimum in THRESHOLDS.items():
        d = summary[key]
        if d["total"] and d["ok"] / d["total"] < minimum:
            problems.append(f"{key}: {d['ok']}/{d['total']}")
    if summary["repeated_questions"]:
        problems.append(f"repeated questions: {summary['repeated_questions']}")
    assert not problems, json.dumps(
        {"problems": problems, "failures": summary["failures"]}, indent=1, ensure_ascii=False
    )[:6000]


@pytest.mark.parametrize("case", runner.load()["validation"], ids=lambda c: c["id"])
async def test_validation_case(seeded, case) -> None:  # noqa: ANN001
    out = [x for x in await runner.run_validation(seeded, {"validation": [case]})][0]
    assert out["passed"], out
