"""A batch door to the internal tools, for the test suite and the evaluation script only.

create_app() never mounts it (tests/test_security.py checks that). The live agent uses the
eight-tool contract in app/dograh/."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import workspace
from app.db import get_db
from app.integrations import tool_registry
from app.models import Call
from app.voice import runtime


def _d(v: Any) -> dict[str, Any]:
    return runtime._as_dict(v)


def router(workspace_id: uuid.UUID, prefix: str = "/_harness") -> APIRouter:
    r = APIRouter(prefix=prefix)

    async def call_for(db: AsyncSession, raw: dict[str, Any]) -> Call:
        cid = str(raw.get("id") or "unknown")[:120]
        call = await db.scalar(select(Call).where(Call.external_call_id == cid))
        if call is None:
            number = _d(raw.get("customer")).get("number")
            call = Call(
                external_call_id=cid,
                channel="phone" if "Phone" in str(raw.get("type")) else "web",
                caller_number=number,
                data_source="demo" if workspace.is_demo() else "client",
            )
            db.add(call)
            await db.flush()
        return call

    @r.post("/tools")
    async def tools(request: Request, db: Annotated[AsyncSession, Depends(get_db)]) -> dict:
        await workspace.use(db, workspace_id)
        try:
            message = _d(_d(await request.json()).get("message"))
        except ValueError:
            raise HTTPException(400, "Body must be JSON") from None
        call = await call_for(db, _d(message.get("call")))
        out = []
        for item in message.get("toolCallList") or []:
            fn = _d(item.get("function"))
            name = tool_registry.internal_name_for(fn.get("name")) or str(fn.get("name"))
            result = await runtime.run_tool(db, call, item["id"], name, _d(fn.get("arguments")))
            out.append({"toolCallId": item["id"], "result": runtime.encode(result)})
        await db.commit()
        return {"results": out}

    @r.post("/finish")
    async def finish(request: Request, db: Annotated[AsyncSession, Depends(get_db)]) -> dict:
        """End a call: transcript check, transfers, summary."""
        await workspace.use(db, workspace_id)
        body = await request.json()
        call = await call_for(db, {"id": body["call_id"]})
        call.status, call.ended_reason = "ended", body.get("ended_reason")
        call.duration_seconds = body.get("duration")
        if body.get("transcript"):
            call.transcript = body["transcript"]
            await runtime.audit_call(db, call)
        await runtime.settle_transfers(db, call, body.get("ended_reason") or "")
        await runtime.write_summary(db, call)
        await db.commit()
        return {"ok": True}

    return r
