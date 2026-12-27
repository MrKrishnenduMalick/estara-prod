"""Evidence identifiers. Every fact a tool returns names the record it came from:

    unit:EST-AE-DXB-0012@20261227T101500   the unit, as last changed at that moment
    doc:<document id>:v3#12                passage 12 of version 3 of a verified document
    project:<id>   slot:<id>   visit:<id>

The full result is also stored with the call (tool_calls), so an identifier can be checked
against what the agent was actually told."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from app import workspace
from app.models import Property

DEFAULT_STALE_DAYS = 30


def unit(p: Property) -> str:
    return f"unit:{p.property_code}@{(p.updated_at or p.created_at):%Y%m%dT%H%M%S}"


def document(passage: dict[str, Any], position: int | None = None) -> str:
    where = passage.get("ordinal", position)
    return f"doc:{passage['document_id']}:v{passage['version']}" + (
        f"#{where}" if where is not None else ""
    )


def stale_days() -> int:
    return int(workspace.setting("inventory_stale_days", DEFAULT_STALE_DAYS))


def is_fresh(p: Property) -> bool:
    """Was price and availability confirmed recently enough to be stated as current? The
    fictional demo inventory never goes stale."""
    if p.data_source == "demo":
        return True
    at = p.verified_at
    return at is not None and at >= datetime.now(UTC) - timedelta(days=stale_days())
