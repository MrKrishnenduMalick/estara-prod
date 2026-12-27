"""The ESTARA API: one FastAPI app for the dashboard, the website, Dograh and message
providers."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError

from app import auth, dbguard, logs
from app.db import sessionmaker
from app.dograh import gateway
from app.routers import (
    admin,
    crm,
    imports,
    integrations,
    intelligence,
    knowledge,
    llm_keys,
    onboarding,
    ops,
    properties,
    public,
    records,
    webhooks,
)
from app.secretbox import SecretError
from app.settings import get_settings
from app.voice import tts_bridge

log = logging.getLogger("estara")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Refuse to serve with an unsafe configuration or a database role that could cross
    workspaces. In development the same problems are printed loudly."""
    s = get_settings()
    async with sessionmaker()() as db:
        issues = s.problems() + await dbguard.problems(db)
    if issues and s.environment == "production":
        raise RuntimeError("ESTARA will not start: " + "; ".join(issues))
    for i in issues:
        log.warning("UNSAFE FOR PRODUCTION: %s", i)
    yield


def create_app() -> FastAPI:
    s = get_settings()
    logs.configure()
    prod = s.environment == "production"
    app = FastAPI(
        title="ESTARA API",
        version="2.1.0",
        docs_url=None if prod else "/api/docs",
        openapi_url=None if prod else "/api/openapi.json",
        redoc_url=None,
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=s.origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
        expose_headers=["Content-Disposition"],
        max_age=600,
    )

    @app.middleware("http")
    async def headers_and_trace(request: Request, call_next):  # noqa: ANN001, ANN202
        trace, t = uuid.uuid4().hex[:12], time.perf_counter()
        response = await call_next(request)
        response.headers["X-Request-Id"] = trace
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Cache-Control", "no-store")
        if prod:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        ms = int((time.perf_counter() - t) * 1000)
        if response.status_code >= 500 or ms > 3000:
            log.warning(
                "%s %s -> %s in %s ms [%s]",
                request.method,
                request.url.path,
                response.status_code,
                ms,
                trace,
                extra={
                    "fields": {
                        "request_id": trace,
                        "method": request.method,
                        "path": request.url.path,
                        "status": response.status_code,
                        "ms": ms,
                    }
                },
            )
        return response

    @app.exception_handler(RequestValidationError)
    async def validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Only field names: the values may include a secret someone just typed.
        fields = sorted({".".join(str(x) for x in e["loc"][1:]) or "body" for e in exc.errors()})
        return JSONResponse({"detail": f"Check these fields: {', '.join(fields)}"}, 422)

    @app.exception_handler(SecretError)
    async def secret(_: Request, exc: SecretError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, 409)

    @app.exception_handler(DBAPIError)
    async def database(_: Request, exc: DBAPIError) -> JSONResponse:
        state = getattr(exc.orig, "sqlstate", None)
        if state == "42501":  # refused by a row policy or the visit rule
            what = (
                "Only a signed-in member of the team can confirm a visit"
                if "visit_" in str(exc.orig)
                else "Not allowed"
            )
            return JSONResponse({"detail": what}, 403)
        log.error("database error %s: %s", state, type(exc.orig).__name__)
        return JSONResponse({"detail": "The database could not complete that"}, 500)

    for r in (
        admin.health,
        auth.router,
        properties.router,
        properties.public,
        public.router,
        imports.router,
        crm.router,
        ops.router,
        records.router,
        admin.router,
        onboarding.router,
        integrations.router,
        llm_keys.router,
        knowledge.router,
        intelligence.router,
        gateway.router,
        tts_bridge.router,
        webhooks.router,
    ):
        app.include_router(r)
    return app


app = create_app()
