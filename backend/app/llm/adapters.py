"""One normalised request and answer, and the two wire formats behind it.

Messages keep the same shape across providers, including tool calls and their results, so a
conversation can move to another provider half-way without losing anything."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.llm.catalog import abilities
from app.providers.http import message_of, retry_after


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]


@dataclass
class Message:
    role: str  # system user assistant tool
    content: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)  # id, name, arguments (dict)
    tool_call_id: str | None = None
    tool_name: str | None = None


@dataclass
class Request:
    messages: list[Message]
    tools: list[Tool] = field(default_factory=list)
    schema: dict[str, Any] | None = None  # JSON Schema the answer must follow
    schema_name: str = "answer"
    max_tokens: int = 1500
    temperature: float = 0.1

    @property
    def needs_tools(self) -> bool:
        return bool(self.tools) or any(m.role == "tool" or m.tool_calls for m in self.messages)


@dataclass
class Answer:
    text: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    input_tokens: int | None = None
    output_tokens: int | None = None
    limits: dict[str, str] = field(default_factory=dict)


# What went wrong, and what the gateway may do about it.
RETRY_SAME = {"server_error", "network"}  # not timeouts: the first request may be charged
NEXT_KEY = {
    "rate_limited",
    "quota_exhausted",
    "authentication_failed",
    "server_error",
    "network",
    "timeout",
}
NEXT_ROUTE = {"model_unavailable", "bad_output", "unsupported"}


class LlmError(RuntimeError):
    def __init__(
        self,
        kind: str,
        message: str,
        *,
        status: int | None = None,
        wait: float | None = None,
        limits: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.status = status
        self.wait = wait
        self.limits = limits or {}


_LIMIT_HEADERS = (
    "x-ratelimit-limit-requests",
    "x-ratelimit-remaining-requests",
    "x-ratelimit-reset-requests",
    "x-ratelimit-limit-tokens",
    "x-ratelimit-remaining-tokens",
    "x-ratelimit-reset-tokens",
)


def limits_of(r: httpx.Response) -> dict[str, str]:
    return {h.removeprefix("x-ratelimit-"): r.headers[h] for h in _LIMIT_HEADERS if h in r.headers}


def classify(r: httpx.Response) -> LlmError:
    text = message_of(r)
    low = text.lower()
    code = ""
    try:
        err = r.json()
        err = err[0] if isinstance(err, list) and err else err
        err = err.get("error") if isinstance(err, dict) else None
        if isinstance(err, dict):
            code = f"{err.get('code', '')} {err.get('type', '')} {err.get('status', '')}".lower()
    except ValueError:
        pass
    s, wait = r.status_code, retry_after(r.headers)
    if s == 429 or s == 498:
        out_of = any(w in low for w in ("per day", "perday", "daily", "billing", "credit"))
        kind = (
            "quota_exhausted"
            if "insufficient_quota" in code or out_of or (wait or 0) > 900
            else "rate_limited"
        )
    elif s == 402:
        kind = "quota_exhausted"
    elif s in (401, 403) or "api key not valid" in low or "api_key_invalid" in low:
        kind = "authentication_failed"
    elif (
        s == 404
        or "decommissioned" in low
        or "model_not_found" in code
        or "model_decommissioned" in code
    ):
        kind = "model_unavailable"
    elif s >= 500:
        kind = "server_error"
    elif s == 408:
        kind = "timeout"
    else:
        kind = "invalid_request"
    return LlmError(kind, text, status=s, wait=wait, limits=limits_of(r))


# ---------------------------------------------------------------- OpenAI-style (Groq, OpenAI)


def openai_body(req: Request, provider: str, model: str) -> dict[str, Any]:
    can = abilities(provider, model)
    messages: list[dict[str, Any]] = []
    for m in req.messages:
        item: dict[str, Any] = {"role": m.role, "content": m.content}
        if m.tool_calls:
            item["tool_calls"] = [
                {
                    "id": c["id"],
                    "type": "function",
                    "function": {"name": c["name"], "arguments": json.dumps(c["arguments"])},
                }
                for c in m.tool_calls
            ]
        if m.role == "tool":
            item["tool_call_id"] = m.tool_call_id
        messages.append(item)
    body: dict[str, Any] = {"model": model, "messages": messages}
    # OpenAI's newer models take max_completion_tokens and only their default temperature.
    if provider == "openai":
        body["max_completion_tokens"] = req.max_tokens
    else:
        body["max_tokens"], body["temperature"] = req.max_tokens, req.temperature
    if req.tools:
        body["tools"] = [
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.parameters,
                },
            }
            for t in req.tools
        ]
    if req.schema:
        if can.json_schema:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": req.schema_name, "schema": req.schema, "strict": True},
            }
        else:
            body["response_format"] = {"type": "json_object"}
            messages.insert(0, _schema_note(req.schema))
    return body


def _schema_note(schema: dict[str, Any]) -> dict[str, str]:
    return {
        "role": "system",
        "content": "Answer with one JSON object that follows this JSON Schema exactly, and "
        "nothing else:\n" + json.dumps(schema, separators=(",", ":")),
    }


def openai_answer(data: dict[str, Any]) -> Answer:
    msg = ((data.get("choices") or [{}])[0]).get("message") or {}
    calls = []
    for c in msg.get("tool_calls") or []:
        fn = c.get("function") or {}
        try:
            args = json.loads(fn.get("arguments") or "{}")
        except ValueError:
            raise LlmError("bad_output", "The model sent unreadable tool arguments") from None
        calls.append({"id": c.get("id"), "name": fn.get("name"), "arguments": args})
    usage = data.get("usage") or {}
    return Answer(
        msg.get("content") or "",
        calls,
        usage.get("prompt_tokens"),
        usage.get("completion_tokens"),
    )


# ---------------------------------------------------------------- Gemini


_GEMINI_DROP = {"additionalProperties", "$schema", "title", "default", "examples", "strict"}


def gemini_schema(node: Any, defs: dict[str, Any] | None = None) -> Any:
    """Gemini reads a subset of JSON Schema: resolve $ref, drop what it does not know."""
    if isinstance(node, list):
        return [gemini_schema(x, defs) for x in node]
    if not isinstance(node, dict):
        return node
    defs = defs or node.get("$defs") or {}
    if "$ref" in node:
        return gemini_schema(defs[node["$ref"].rsplit("/", 1)[-1]], defs)
    if "anyOf" in node:
        real = [x for x in node["anyOf"] if x.get("type") != "null"]
        if len(real) == 1:
            rest = {k: v for k, v in node.items() if k != "anyOf"}
            return gemini_schema({**rest, **real[0], "nullable": True}, defs)
    out = {}
    for k, v in node.items():
        if v is None or k == "$defs":
            continue
        if k == "properties":
            out[k] = {name: gemini_schema(x, defs) for name, x in v.items()}
        elif k not in _GEMINI_DROP:
            out[k] = gemini_schema(v, defs)
    return out


def gemini_body(req: Request) -> dict[str, Any]:
    system = "\n\n".join(m.content for m in req.messages if m.role == "system")
    contents: list[dict[str, Any]] = []

    def add(role: str, parts: list[dict[str, Any]]) -> None:
        if contents and contents[-1]["role"] == role:
            contents[-1]["parts"] += parts
        else:
            contents.append({"role": role, "parts": parts})

    names: dict[str, str] = {}
    for m in req.messages:
        if m.role == "system":
            continue
        if m.role == "assistant":
            parts: list[dict[str, Any]] = [{"text": m.content}] if m.content else []
            for c in m.tool_calls:
                names[c["id"]] = c["name"]
                parts.append({"functionCall": {"name": c["name"], "args": c["arguments"]}})
            add("model", parts or [{"text": ""}])
        elif m.role == "tool":
            name = m.tool_name or names.get(m.tool_call_id or "", "tool")
            try:
                value = json.loads(m.content)
            except ValueError:
                value = m.content
            response = value if isinstance(value, dict) else {"result": value}
            add("user", [{"functionResponse": {"name": name, "response": response}}])
        else:
            add("user", [{"text": m.content}])
    config: dict[str, Any] = {"maxOutputTokens": req.max_tokens, "temperature": req.temperature}
    if req.schema:
        config["responseMimeType"] = "application/json"
        config["responseSchema"] = gemini_schema(req.schema)
    body: dict[str, Any] = {"contents": contents, "generationConfig": config}
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    if req.tools:
        body["tools"] = [
            {
                "functionDeclarations": [
                    {
                        "name": t.name,
                        "description": t.description,
                        "parameters": gemini_schema(t.parameters),
                    }
                    for t in req.tools
                ]
            }
        ]
    return body


def gemini_answer(data: dict[str, Any]) -> Answer:
    cand = (data.get("candidates") or [{}])[0]
    parts = (cand.get("content") or {}).get("parts") or []
    if not parts:
        why = cand.get("finishReason") or (data.get("promptFeedback") or {}).get("blockReason")
        raise LlmError("bad_output", f"Gemini returned no answer ({why or 'no reason given'})")
    calls = [
        {
            "id": f"call_{i}",
            "name": p["functionCall"]["name"],
            "arguments": p["functionCall"].get("args") or {},
        }
        for i, p in enumerate(parts)
        if "functionCall" in p
    ]
    usage = data.get("usageMetadata") or {}
    return Answer(
        "".join(p.get("text", "") for p in parts if not p.get("thought")),
        calls,
        usage.get("promptTokenCount"),
        usage.get("candidatesTokenCount"),
    )


# ---------------------------------------------------------------- the call


async def send(
    provider: str,
    style: str,
    base_url: str,
    key: str,
    model: str,
    req: Request,
    *,
    timeout: float,  # noqa: ASYNC109  (httpx applies it per phase)
    transport: httpx.AsyncBaseTransport | None = None,
) -> Answer:
    if style == "gemini":
        url = f"{base_url}/models/{model}:generateContent"
        headers, body = {"x-goog-api-key": key}, gemini_body(req)
    else:
        url = f"{base_url}/chat/completions"
        headers, body = {"Authorization": f"Bearer {key}"}, openai_body(req, provider, model)
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(timeout, connect=6), transport=transport
        ) as http:
            r = await http.post(url, headers=headers, json=body)
    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
        raise LlmError("network", f"Could not connect ({type(exc).__name__})") from None
    except httpx.TimeoutException:
        raise LlmError("timeout", f"No answer within {timeout:g} seconds") from None
    except httpx.HTTPError as exc:
        raise LlmError("network", f"Connection broke ({type(exc).__name__})") from None
    if r.status_code >= 300:
        raise classify(r)
    try:
        data = r.json()
        answer = gemini_answer(data) if style == "gemini" else openai_answer(data)
    except (ValueError, KeyError, TypeError, AttributeError):
        raise LlmError("bad_output", "The provider's answer could not be read") from None
    answer.limits = limits_of(r)
    return answer


async def models(
    style: str, base_url: str, key: str, transport: httpx.AsyncBaseTransport | None = None
) -> tuple[list[str], int, dict[str, str]]:
    """List models: proves the key works without spending tokens."""
    began = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=12, transport=transport) as http:
            r = (
                await http.get(
                    f"{base_url}/models",
                    params={"pageSize": 1000},
                    headers={"x-goog-api-key": key},
                )
                if style == "gemini"
                else await http.get(
                    f"{base_url}/models", headers={"Authorization": f"Bearer {key}"}
                )
            )
    except httpx.TimeoutException:
        raise LlmError("timeout", "No answer in time") from None
    except httpx.HTTPError as exc:
        raise LlmError("network", f"Could not connect ({type(exc).__name__})") from None
    if r.status_code >= 300:
        raise classify(r)
    data = r.json()
    names = (
        [m["name"].removeprefix("models/") for m in data.get("models", [])]
        if style == "gemini"
        else [m["id"] for m in data.get("data", [])]
    )
    return sorted(names), int((time.monotonic() - began) * 1000), limits_of(r)
