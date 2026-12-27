"""Providers, the locked default route, and what each model can do.

The locked plan names Groq Llama 3.3 70B with Gemini as fallback, and that is the default
route here. Groq shut that model down for free and developer accounts on 16 August 2026
(console.groq.com/docs/deprecations); committed-spend enterprise accounts keep it. ESTARA
does not swap it silently: the gateway reports it as unavailable, uses the fallback, and the
dashboard asks an administrator to approve a replacement."""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Provider:
    key: str
    label: str
    style: str  # openai | gemini
    base_url: str
    key_hint: str
    docs: str


PROVIDERS: dict[str, Provider] = {
    "groq": Provider(
        "groq",
        "Groq",
        "openai",
        "https://api.groq.com/openai/v1",
        "gsk_…",
        "https://console.groq.com/keys",
    ),
    "gemini": Provider(
        "gemini",
        "Google Gemini",
        "gemini",
        "https://generativelanguage.googleapis.com/v1beta",
        "AIza…",
        "https://aistudio.google.com/apikey",
    ),
    "openai": Provider(
        "openai",
        "OpenAI",
        "openai",
        "https://api.openai.com/v1",
        "sk-…",
        "https://platform.openai.com/api-keys",
    ),
    "custom": Provider(
        "custom",
        "Other (OpenAI-compatible)",
        "openai",
        "",
        "",
        "",
    ),
}
LOCKED_PRIMARY = {"provider": "groq", "model": "llama-3.3-70b-versatile"}
LOCKED_FALLBACK = {"provider": "gemini", "model": "gemini-3.8-flash"}
DEFAULT_ROUTES = [LOCKED_PRIMARY, LOCKED_FALLBACK]


@dataclass(frozen=True)
class Abilities:
    tools: bool = True
    json_schema: bool = False  # strict schema output; otherwise JSON mode plus validation
    json_mode: bool = True


# First match wins. An unknown model is assumed to do plain text only unless it is listed, so
# the gateway never hands a tool or JSON task to a model that may not support it.
_RULES: list[tuple[str, str, Abilities]] = [
    ("groq", r"llama-3\.3-70b", Abilities(json_schema=False)),
    ("groq", r"openai/gpt-oss-", Abilities(json_schema=True)),
    ("groq", r"qwen/", Abilities()),
    ("groq", r"guard|whisper|tts|orpheus", Abilities(tools=False, json_mode=False)),
    ("gemini", r"gemini-", Abilities(json_schema=True)),
    ("openai", r"gpt-|o\d", Abilities(json_schema=True)),
    ("custom", r"llama-?3\.[13]|gpt-oss|qwen|mistral|deepseek", Abilities()),
]
RETIRED = {
    ("groq", "llama-3.3-70b-versatile"): "Groq shut this model down on 16 August 2026 for free "
    "and developer accounts (enterprise committed-spend accounts keep it). Groq recommends "
    "openai/gpt-oss-120b.",
}
SUGGESTED = {
    "groq": ["llama-3.3-70b-versatile", "openai/gpt-oss-120b", "openai/gpt-oss-20b"],
    "gemini": ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite"],
    "openai": [],
    "custom": [],
}


def abilities(provider: str, model: str) -> Abilities:
    for p, pattern, a in _RULES:
        if p == provider and re.search(pattern, model, re.I):
            return a
    return Abilities(tools=False, json_mode=False)
