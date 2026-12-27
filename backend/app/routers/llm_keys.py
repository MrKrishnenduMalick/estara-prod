"""API keys for language models: any number per provider, in any order. A saved key is never
sent back; the dashboard sees its name, last four characters and health."""

from __future__ import annotations

import hashlib
import hmac
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import secretbox
from app.audit import record
from app.auth import CurrentUser, client_ip, require
from app.db import get_db, workspace_of
from app.llm import catalog, gateway
from app.models import LlmKey, LlmRequest, Setting
from app.providers.http import UrlError, check_url
from app.settings import get_settings

router = APIRouter(prefix="/api/llm", tags=["language models"])
Db = Annotated[AsyncSession, Depends(get_db)]
Admin = Annotated[CurrentUser, Depends(require("keys.manage"))]


def _iso(v: datetime | None) -> str | None:
    return v.isoformat() if v else None


def key_row(k: LlmKey) -> dict[str, Any]:
    now = datetime.now(UTC)
    resting = k.cooldown_until if k.cooldown_until and k.cooldown_until > now else None
    return {
        "id": str(k.id),
        "provider": k.provider,
        "name": k.name,
        "masked": secretbox.mask(k.last4),
        "enabled": k.enabled,
        "priority": k.priority,
        "model": k.model,
        "base_url": k.base_url,
        "quota_group": k.quota_group,
        # a rest that has ended means the key is ready to be tried again
        "health": k.health
        if resting or k.health in ("healthy", "authentication_failed", "untested")
        else "degraded",
        "resting_until": _iso(resting),
        "last_success_at": _iso(k.last_success_at),
        "last_failure_at": _iso(k.last_failure_at),
        "last_error_class": k.last_error_class,
        "last_error": k.last_error,
        "limits": k.limits,
        "success_count": k.success_count,
        "failure_count": k.failure_count,
        "created_by": k.created_by,
        "created_at": k.created_at.isoformat(),
        "rotated_at": _iso(k.rotated_at),
    }


def _fingerprint(ws: uuid.UUID, provider: str, secret: str) -> str:
    """Recognises the same key entered twice, without storing anything that identifies it."""
    pepper = get_settings().session_secret.get_secret_value().encode()
    return hmac.new(pepper, f"{ws}|{provider}|{secret}".encode(), hashlib.sha256).hexdigest()


async def _get(db: AsyncSession, key_id: uuid.UUID) -> LlmKey:
    k = await db.get(LlmKey, key_id)
    if k is None or k.revoked_at is not None:
        raise HTTPException(404, "Key not found")
    return k


@router.get("")
async def overview(db: Db, _: Admin) -> dict[str, Any]:
    ws = workspace_of(db)
    keys = list(
        await db.scalars(
            select(LlmKey)
            .where(LlmKey.revoked_at.is_(None))
            .order_by(LlmKey.provider, LlmKey.priority, LlmKey.created_at)
        )
    )
    conf = await gateway.settings(ws)
    since = datetime.now(UTC) - timedelta(days=7)
    usage = (
        await db.execute(
            select(
                LlmRequest.provider,
                LlmRequest.model,
                LlmRequest.status,
                func.count(),
                func.sum(LlmRequest.input_tokens),
                func.sum(LlmRequest.output_tokens),
                func.percentile_cont(0.5).within_group(LlmRequest.duration_ms),
            )
            .where(LlmRequest.created_at >= since)
            .group_by(LlmRequest.provider, LlmRequest.model, LlmRequest.status)
        )
    ).all()
    from app.routers.integrations import llm_state

    states = await llm_state(db)
    return {
        "providers": [
            {
                "key": p.key,
                "name": p.label,
                "key_hint": p.key_hint,
                "docs": p.docs,
                "needs_address": not p.base_url,
                "suggested_models": catalog.SUGGESTED[p.key],
                "state": states.get(p.key, {}).get("state", "not_configured"),
                "keys": states.get(p.key, {}).get("keys", 0),
                "usable": states.get(p.key, {}).get("usable", 0),
            }
            for p in catalog.PROVIDERS.values()
        ],
        "keys": [key_row(k) for k in keys],
        "routing": conf
        | {
            "locked_default": conf["routes"] == catalog.DEFAULT_ROUTES,
            "warnings": [
                {"provider": r["provider"], "model": r["model"], "message": msg}
                for r in conf["routes"]
                if (msg := catalog.RETIRED.get((r["provider"], r["model"])))
            ],
        },
        "last_7_days": [
            {
                "provider": u[0],
                "model": u[1],
                "status": u[2],
                "requests": u[3],
                "input_tokens": int(u[4] or 0),
                "output_tokens": int(u[5] or 0),
                "median_ms": int(u[6]) if u[6] is not None else None,
            }
            for u in usage
        ],
    }


class KeyIn(BaseModel):
    provider: str
    name: str = Field(min_length=1, max_length=80)
    secret: str = Field(min_length=8, max_length=500)
    model: str | None = Field(None, max_length=120)
    base_url: str | None = Field(None, max_length=300)
    quota_group: str | None = Field(None, max_length=60)

    @field_validator("secret")
    @classmethod
    def _secret(cls, v: str) -> str:
        v = v.strip()
        if any(c.isspace() for c in v) or not v.isascii():
            raise ValueError("A key has no spaces or special characters")
        return v


@router.post("/keys")
async def add_key(body: KeyIn, request: Request, db: Db, user: Admin) -> dict[str, Any]:
    p = catalog.PROVIDERS.get(body.provider)
    if p is None:
        raise HTTPException(422, "Unknown provider")
    ws = workspace_of(db)
    base = None
    if not p.base_url:
        try:
            base = await check_url(body.base_url or "")
        except UrlError as exc:
            raise HTTPException(422, f"Address: {exc}") from None
        if not body.model:
            raise HTTPException(422, "Enter the model this provider should use")
    fp = _fingerprint(ws, p.key, body.secret)
    if await db.scalar(
        select(LlmKey.id).where(LlmKey.fingerprint == fp, LlmKey.revoked_at.is_(None))
    ):
        raise HTTPException(409, "This key is already saved")
    top = await db.scalar(select(func.max(LlmKey.priority)).where(LlmKey.provider == p.key))
    k = LlmKey(
        provider=p.key,
        name=body.name.strip(),
        secret_enc=secretbox.seal(body.secret, ws, "llm-key"),
        last4=secretbox.last4(body.secret),
        fingerprint=fp,
        base_url=base,
        model=body.model or None,
        quota_group=(body.quota_group or "").strip() or None,
        priority=(top or 0) + 10,
        created_by=user.member.email,
    )
    db.add(k)
    await db.flush()
    await record(
        db,
        user.member,
        "llm_key.add",
        entity="llm_key",
        entity_id=k.id,
        detail={"provider": p.key, "name": k.name},
        ip=client_ip(request),
    )
    await db.commit()
    result = await gateway.test_key(ws, k)
    await db.refresh(k)
    return {"key": key_row(k), "test": result}


class KeyPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=80)
    enabled: bool | None = None
    model: str | None = Field(None, max_length=120)
    quota_group: str | None = Field(None, max_length=60)


@router.patch("/keys/{key_id}")
async def patch_key(
    key_id: uuid.UUID, body: KeyPatch, request: Request, db: Db, user: Admin
) -> dict[str, Any]:
    k = await _get(db, key_id)
    given = body.model_dump(exclude_unset=True)
    if given.get("name"):
        k.name = given["name"].strip()
    if given.get("enabled") is not None:
        k.enabled = given["enabled"]
    if "model" in given:
        if not given["model"] and k.provider == "custom":
            raise HTTPException(422, "Enter the model this provider should use")
        k.model = given["model"] or None
    if "quota_group" in given:
        k.quota_group = (given["quota_group"] or "").strip() or None
    await record(
        db,
        user.member,
        "llm_key.update",
        entity="llm_key",
        entity_id=k.id,
        detail={f: v for f, v in given.items()},
        ip=client_ip(request),
    )
    await db.commit()
    await db.refresh(k)
    return key_row(k)


class RotateIn(BaseModel):
    secret: str = Field(min_length=8, max_length=500)

    _clean = field_validator("secret")(KeyIn._secret.__func__)


@router.post("/keys/{key_id}/rotate")
async def rotate(
    key_id: uuid.UUID, body: RotateIn, request: Request, db: Db, user: Admin
) -> dict[str, Any]:
    """Replace the secret and keep the name, order and history."""
    k = await _get(db, key_id)
    ws = workspace_of(db)
    k.secret_enc = secretbox.seal(body.secret, ws, "llm-key")
    k.last4 = secretbox.last4(body.secret)
    k.fingerprint = _fingerprint(ws, k.provider, body.secret)
    k.rotated_at = datetime.now(UTC)
    k.health, k.failures, k.cooldown_until = "untested", 0, None
    k.last_error = k.last_error_class = None
    await record(
        db,
        user.member,
        "llm_key.rotate",
        entity="llm_key",
        entity_id=k.id,
        detail={"name": k.name},
        ip=client_ip(request),
    )
    await db.commit()
    result = await gateway.test_key(ws, k)
    await db.refresh(k)
    return {"key": key_row(k), "test": result}


@router.post("/keys/{key_id}/test")
async def test(key_id: uuid.UUID, db: Db, _: Admin) -> dict[str, Any]:
    k = await _get(db, key_id)
    await db.commit()
    result = await gateway.test_key(workspace_of(db), k)
    await db.refresh(k)
    return {"key": key_row(k), "test": result}


@router.delete("/keys/{key_id}")
async def remove(key_id: uuid.UUID, request: Request, db: Db, user: Admin) -> dict[str, bool]:
    """The encrypted secret is destroyed; the row stays so past requests keep their key name."""
    k = await _get(db, key_id)
    k.revoked_at, k.enabled, k.secret_enc = datetime.now(UTC), False, ""
    k.fingerprint = ""
    await record(
        db,
        user.member,
        "llm_key.remove",
        entity="llm_key",
        entity_id=k.id,
        detail={"provider": k.provider, "name": k.name},
        ip=client_ip(request),
    )
    await db.commit()
    return {"ok": True}


class OrderIn(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=500)


@router.put("/keys/order")
async def order(body: OrderIn, request: Request, db: Db, user: Admin) -> dict[str, bool]:
    for i, key_id in enumerate(body.ids):
        (await _get(db, key_id)).priority = (i + 1) * 10
    await record(db, user.member, "llm_key.order", entity="llm_key", ip=client_ip(request))
    await db.commit()
    return {"ok": True}


class Route(BaseModel):
    provider: str
    model: str = Field(min_length=1, max_length=120)


class RoutingIn(BaseModel):
    routes: list[Route] = Field(min_length=1, max_length=8)
    timeout_seconds: int = Field(25, ge=3, le=120)
    deadline_seconds: int = Field(60, ge=5, le=300)
    max_attempts: int = Field(6, ge=1, le=20)
    approve_change: bool = False


@router.put("/routing")
async def set_routing(body: RoutingIn, request: Request, db: Db, user: Admin) -> dict[str, Any]:
    """Change the provider order or models. The first Groq and Gemini models also become the
    live voice agent's models the next time the agent is set up in Dograh."""
    routes = [r.model_dump() for r in body.routes]
    for r in routes:
        if r["provider"] not in catalog.PROVIDERS:
            raise HTTPException(422, f"Unknown provider {r['provider']}")
    before = await gateway.settings(workspace_of(db))
    if routes != before["routes"] and not body.approve_change:
        raise HTTPException(
            409,
            "This changes the approved models. Confirm the change to apply it",
        )
    value = body.model_dump(exclude={"approve_change"})
    row = await db.get(Setting, "llm_routing")
    if row is None:
        db.add(Setting(key="llm_routing", value=value))
    else:
        row.value = value
    await record(
        db,
        user.member,
        "llm_routing.update",
        entity="setting",
        entity_id="llm_routing",
        detail={"from": before["routes"], "to": routes},
        ip=client_ip(request),
    )
    await db.commit()
    return await gateway.settings(workspace_of(db))


@router.get("/requests")
async def requests(db: Db, _: Admin, limit: int = 50) -> list[dict[str, Any]]:
    """The trace: which provider, model and key answered, and every attempt before it."""
    rows = await db.scalars(
        select(LlmRequest).order_by(LlmRequest.created_at.desc()).limit(min(limit, 200))
    )
    return [
        {
            "id": str(r.id),
            "task": r.task,
            "status": r.status,
            "provider": r.provider,
            "model": r.model,
            "attempts": r.attempts,
            "input_tokens": r.input_tokens,
            "output_tokens": r.output_tokens,
            "ms": r.duration_ms,
            "error": r.error,
            "at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.post("/try")
async def try_route(db: Db, _: Admin) -> dict[str, Any]:
    """Send one tiny request through the whole gateway, exactly as real work goes."""
    from app.llm.adapters import Message, Request

    await db.commit()
    try:
        done = await gateway.complete(
            workspace_of(db),
            Request([Message("user", "Reply with the single word: ready")], max_tokens=200),
            task="test",
        )
    except gateway.GatewayError as exc:
        return {"ok": False, "problem": exc.kind, "message": str(exc), "attempts": exc.attempts}
    row = await db.get(LlmRequest, done.request_id)
    return {
        "ok": True,
        "provider": done.provider,
        "model": done.model,
        "said": done.answer.text[:80],
        "attempts": row.attempts if row else [],
    }
