"""Stand-ins for outside services. They check what they receive as strictly as the real ones
are documented to, so a wrong request fails here instead of on a client's first call."""

from __future__ import annotations

import json
import uuid
from collections import defaultdict
from typing import Any

import httpx

BASE = "http://dograh.test"


class FakeDograh:
    """The parts of Dograh's API that provisioning and completion use (paths, methods and
    response fields as in its source, December 2026)."""

    key = "dg_test_key_000000001"

    def __init__(self) -> None:
        self.credentials: dict[str, dict] = {}
        self.tools: dict[str, dict] = {}
        self.connections: dict[str, dict] = {}
        self.configurations: dict[str, dict] = {}
        self.workflows: dict[int, dict] = {}
        self.published: list[int] = []
        self.files: dict[str, tuple[bytes, str]] = {}
        self.runs: dict[str, dict] = {}
        self.fail: dict[str, int] = {}
        self.log: list[tuple[str, str]] = []

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, r: httpx.Request) -> httpx.Response:
        path = r.url.path
        self.log.append((r.method, path))
        for part, code in list(self.fail.items()):
            if part in path:
                return httpx.Response(code, json={"detail": f"simulated {code}"})
        if path.startswith("/api/v1/public/download/"):
            f = self.files.get(path)
            return (
                httpx.Response(200, content=f[0], headers={"content-type": f[1]})
                if f
                else httpx.Response(404, json={"detail": "Invalid or expired token"})
            )
        if path == "/api/v1/health":
            return httpx.Response(200, json={"status": "ok"})
        if r.headers.get("x-api-key") != self.key:
            return httpx.Response(401, json={"detail": "Invalid or expired API key"})
        body = json.loads(r.content) if r.content else None
        return self.route(r.method, path.removeprefix("/api/v1"), body)

    def route(self, method: str, path: str, body: Any) -> httpx.Response:  # noqa: PLR0911
        ok = lambda x: httpx.Response(200, json=x)  # noqa: E731
        if path == "/workflow/fetch":
            return ok([{"id": i, "name": w["name"]} for i, w in self.workflows.items()])
        if path.startswith("/workflow/fetch/"):
            w = self.workflows.get(int(path.rsplit("/", 1)[1]))
            return ok(w) if w else httpx.Response(404, json={"detail": "not found"})
        if path == "/workflow/create/definition":
            i = 100 + len(self.workflows)
            self.workflows[i] = {"id": i, **body, "workflow_configurations": {}}
            return ok(self.workflows[i])
        if path.endswith("/publish"):
            self.published.append(int(path.split("/")[2]))
            return ok({"id": 1, "version_number": len(self.published), "status": "published"})
        if "/runs/" in path:
            run = self.runs.get(path.rsplit("/", 1)[1])
            return ok(run) if run else httpx.Response(404, json={"detail": "Run not found"})
        if path.startswith("/workflow/") and method == "PUT":
            w = self.workflows[int(path.split("/")[2])]
            w.update(body)
            return ok(w)
        for prefix, store, idf in (
            ("/credentials/", self.credentials, "uuid"),
            ("/tools/", self.tools, "tool_uuid"),
            ("/model-connections/provider-connections", self.connections, "uuid"),
            ("/model-connections/model-configurations", self.configurations, "uuid"),
        ):
            if not path.startswith(prefix):
                continue
            tail = path.removeprefix(prefix).strip("/")
            if method == "GET":
                hidden = {"credential_data", "credentials"}
                return ok([{k: v for k, v in x.items() if k not in hidden} for x in store.values()])
            if method == "POST":
                i = str(uuid.uuid4())
                store[i] = {idf: i, **body}
                return ok({idf: i})
            store[tail].update(body)
            return ok({idf: tail})
        return httpx.Response(404, json={"detail": f"no route {method} {path}"})


class FakeLlm:
    """Groq, Gemini and OpenAI behind one transport. `plan` maps a key to a list of answers,
    used in turn (the last one repeats); an answer is a status, or text to reply with."""

    def __init__(self) -> None:
        self.plan: dict[str, list[Any]] = defaultdict(lambda: ["ready"])
        self.calls: list[tuple[str, str, dict]] = []  # key, model, body
        self.models = {
            "groq": ["llama-3.3-70b-versatile", "openai/gpt-oss-120b"],
            "gemini": ["gemini-3.8-flash"],
        }

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def used(self) -> list[str]:
        return [k for k, _, _ in self.calls]

    def handle(self, r: httpx.Request) -> httpx.Response:
        gemini = "generativelanguage" in r.url.host
        key = (
            r.headers.get("x-goog-api-key", "")
            if gemini
            else r.headers.get("authorization", "").removeprefix("Bearer ")
        )
        if r.method == "GET":
            if key.startswith("bad"):
                return httpx.Response(401, json={"error": {"message": "Invalid API Key"}})
            if gemini:
                return httpx.Response(
                    200, json={"models": [{"name": f"models/{m}"} for m in self.models["gemini"]]}
                )
            return httpx.Response(200, json={"data": [{"id": m} for m in self.models["groq"]]})
        body = json.loads(r.content)
        model = r.url.path.split("/models/")[1].split(":")[0] if gemini else body["model"]
        self.calls.append((key, model, body))
        steps = self.plan[key]
        step = steps.pop(0) if len(steps) > 1 else steps[0]
        if isinstance(step, Exception):
            raise step
        if isinstance(step, httpx.Response):
            return step
        if isinstance(step, int):
            return httpx.Response(step, json={"error": {"message": f"simulated {step}"}})
        text = step(body) if callable(step) else step
        if gemini:
            return httpx.Response(
                200,
                json={
                    "candidates": [{"content": {"parts": [{"text": text}]}}],
                    "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 2},
                },
            )
        return httpx.Response(
            200,
            headers={"x-ratelimit-remaining-requests": "99"},
            json={
                "choices": [{"message": {"role": "assistant", "content": text}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 2},
            },
        )


def wav(seconds: float = 0.1) -> bytes:
    n = int(8000 * seconds)
    head = b"RIFF" + (36 + n * 2).to_bytes(4, "little") + b"WAVEfmt " + (16).to_bytes(4, "little")
    head += b"\x01\x00\x01\x00" + (8000).to_bytes(4, "little") + (16000).to_bytes(4, "little")
    return head + b"\x02\x00\x10\x00data" + (n * 2).to_bytes(4, "little") + b"\x00\x00" * n
