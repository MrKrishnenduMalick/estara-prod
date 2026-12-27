"""The internal tools: one declaration each, next to its handler (app/voice/tools.py,
tools_extra.py, tools_geo.py), with argument checking and dispatch.

These serve the text demo, the scenario library and the evaluation suite, and the live agent's
eight-tool contract (app/dograh/) is built on the same handlers. Administrative operations
(confirming a visit, moving a lead to negotiation, won or lost, deleting data) are never here."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.voice import tools as _tools  # registers every handler (import side effect)

Handler = _tools.Handler


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Handler
    start_message: str

    def definition(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description, "parameters": self.parameters}


def internal_name_for(name: str | None) -> str | None:
    return name if name in names() else None


def specs() -> list[ToolSpec]:
    return [
        ToolSpec(
            name=d["name"],
            description=d["description"],
            parameters=d["parameters"],
            handler=_tools.HANDLERS[d["name"]],
            start_message=_tools.START_MESSAGES.get(d["name"], ""),
        )
        for d in _tools.DEFINITIONS
    ]


def names() -> list[str]:
    return [d["name"] for d in _tools.DEFINITIONS]


def get(name: str) -> ToolSpec | None:
    return next((s for s in specs() if s.name == name), None)


def definitions() -> list[dict[str, Any]]:
    return [s.definition() for s in specs()]


# ---------------------------------------------------------------- argument validation

_TRUE = {"true", "yes", "y", "1"}
_FALSE = {"false", "no", "n", "0"}


def _coerce(value: Any, schema: dict[str, Any], path: str, errors: list[str]) -> Any:
    kind = schema.get("type")
    if value is None:
        return None
    if kind == "string":
        if isinstance(value, int | float | bool):
            value = str(value)
        if not isinstance(value, str):
            errors.append(f"{path} must be text")
            return None
        value = value.strip()[:2000]
        enum = schema.get("enum")
        if enum and value not in enum:
            low = {str(e).lower(): e for e in enum}
            if value.lower().replace(" ", "_") in low:
                return low[value.lower().replace(" ", "_")]
            errors.append(f"{path} must be one of: {', '.join(map(str, enum))}")
            return None
        return value
    if kind == "integer":
        if isinstance(value, bool):
            errors.append(f"{path} must be a whole number")
            return None
        if isinstance(value, int):
            return value
        if isinstance(value, float) and value.is_integer():
            return int(value)
        if isinstance(value, str) and value.strip().lstrip("-").isdigit():
            return int(value.strip())
        errors.append(f"{path} must be a whole number")
        return None
    if kind == "number":
        if isinstance(value, bool):
            errors.append(f"{path} must be a number")
            return None
        if isinstance(value, int | float):
            return value
        try:
            return float(str(value).replace(",", ""))
        except ValueError:
            errors.append(f"{path} must be a number")
            return None
    if kind == "boolean":
        if isinstance(value, bool):
            return value
        if str(value).strip().lower() in _TRUE:
            return True
        if str(value).strip().lower() in _FALSE:
            return False
        errors.append(f"{path} must be true or false")
        return None
    if kind == "array":
        if isinstance(value, str | int | float):
            value = [value]  # a single value where a list is expected
        if not isinstance(value, list):
            errors.append(f"{path} must be a list")
            return None
        item = schema.get("items") or {}
        out = [_coerce(v, item, f"{path}[{i}]", errors) for i, v in enumerate(value[:20])]
        return [v for v in out if v is not None]
    if kind == "object":
        if not isinstance(value, dict):
            errors.append(f"{path} must be an object")
            return None
        props = schema.get("properties")
        if not props:
            return value
        return _object(value, schema, path, errors)
    return value


def _object(value: dict[str, Any], schema: dict[str, Any], path: str, errors: list[str]) -> Any:
    props = schema.get("properties") or {}
    out: dict[str, Any] = {}
    for key, sub in props.items():
        if key in value:
            v = _coerce(value[key], sub, f"{path}.{key}" if path else key, errors)
            if v is not None:
                out[key] = v
    for key in schema.get("required") or []:
        if out.get(key) in (None, "", []):
            errors.append(f"{path + '.' if path else ''}{key} is required")
    return out


def validate(name: str, args: Any) -> tuple[dict[str, Any], list[str]]:
    """Unknown fields are dropped; text numbers and yes/no become numbers and booleans;
    anything that cannot be understood is reported, never guessed."""
    spec = get(name)
    if spec is None:
        return {}, [f"unknown tool {name}"]
    errors: list[str] = []
    clean = _object(args if isinstance(args, dict) else {}, spec.parameters, "", errors)
    return clean, errors


async def dispatch(ctx: _tools.ToolContext, name: str, args: Any) -> tuple[dict[str, Any], bool]:
    """Run one tool. Returns (result, ok). Invalid arguments never reach the handler."""
    spec = get(name)
    if spec is None:
        return {"status": "error", "message": f"Unknown tool {name}"}, False
    clean, errors = validate(name, args)
    if errors:
        return {
            "status": "invalid_arguments",
            "errors": errors[:6],
            "instruction": "Fix these arguments and call the tool again. If you are missing "
            "information, ask the caller for it first.",
        }, False
    return await spec.handler(ctx, clean), True
