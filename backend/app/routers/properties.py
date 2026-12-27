"""Property routes: staff (search, detail, edit, compare, recommend) and public (website)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import distinct, func, or_, select, true, update
from sqlalchemy.ext.asyncio import AsyncSession

from app import vocab
from app.audit import record
from app.auth import CurrentUser, require
from app.crm import service as crm
from app.db import get_db
from app.models import Lead, LeadProperty, Project, Property, UnitHistory
from app.money import USD_RATES, short_price
from app.properties import engine, evidence
from app.routers.public import public_workspace

router = APIRouter(prefix="/api/properties", tags=["properties"])
public = APIRouter(prefix="/api/public", tags=["public"], dependencies=[Depends(public_workspace)])
Db = Annotated[AsyncSession, Depends(get_db)]


def criteria(
    q: str | None,
    country: str | None,
    city: str | None,
    locality: str | None,
    type_: list[str] | None,
    category: str | None,
    listing: str | None,
    beds_min: int | None,
    beds_max: int | None,
    price_min: Decimal | None,
    price_max: Decimal | None,
    currency: str | None,
    area_min: Decimal | None,
    amenity: list[str] | None,
    status: str | None,
    availability: list[str] | None,
    purpose: str | None,
    possession_by: date | None,
    source: str | None,
    sort: str,
    project_id: uuid.UUID | None = None,
) -> engine.Criteria:
    return engine.Criteria(
        q=q,
        countries=[country] if country else [],
        cities=[city] if city else [],
        localities=[locality] if locality else [],
        property_types=type_ or [],
        category=category,
        listing_type=listing,
        bedrooms_min=beds_min,
        bedrooms_max=beds_max,
        price_min=price_min,
        price_max=price_max,
        currency=currency if currency in USD_RATES else None,
        area_min=area_min,
        amenities=amenity or [],
        construction_status=status,
        availability=availability or [],
        purpose=purpose,
        possession_by=possession_by,
        data_source=source,
        sort=sort,
        project_id=project_id,
    )


def filters(
    q: str | None = None,
    country: str | None = None,
    city: str | None = None,
    locality: str | None = None,
    type: Annotated[list[str] | None, Query()] = None,  # noqa: A002
    category: str | None = None,
    listing: str | None = None,
    beds_min: int | None = None,
    beds_max: int | None = None,
    price_min: Decimal | None = None,
    price_max: Decimal | None = None,
    currency: str | None = None,
    area_min: Decimal | None = None,
    amenity: Annotated[list[str] | None, Query()] = None,
    status: str | None = None,
    availability: Annotated[list[str] | None, Query()] = None,
    purpose: str | None = None,
    possession_by: date | None = None,
    source: str | None = None,
    sort: str = "relevance",
    project_id: uuid.UUID | None = None,
) -> engine.Criteria:
    return criteria(
        q,
        country,
        city,
        locality,
        type,
        category,
        listing,
        beds_min,
        beds_max,
        price_min,
        price_max,
        currency,
        area_min,
        amenity,
        status,
        availability,
        purpose,
        possession_by,
        source,
        sort,
        project_id,
    )


@router.get("")
async def list_properties(
    db: Db,
    _: Annotated[CurrentUser, Depends(require("properties.read"))],
    c: Annotated[engine.Criteria, Depends(filters)],
    page: int = 1,
    page_size: int = Query(24, le=100),
) -> dict[str, Any]:
    rows, total = await engine.search(db, c, page=max(1, page), page_size=page_size)
    return {"total": total, "page": page, "items": [engine.card(p) for p in rows]}


@router.get("/projects")
async def projects(
    db: Db,
    _: Annotated[CurrentUser, Depends(require("properties.read"))],
    q: str | None = None,
    page: int = 1,
) -> dict[str, Any]:
    """Projects with their unit counts, taken from the inventory as it is now."""
    size = 50
    live = Property.availability.in_(engine.LIVE)
    cutoff = datetime.now(UTC) - timedelta(days=evidence.stale_days())
    stale = (
        live
        & (Property.data_source != "demo")
        & func.coalesce(Property.verified_at < cutoff, true())
    )
    where = []
    if q and q.strip():
        like = f"%{q.strip()}%"
        where.append(
            or_(Project.name.ilike(like), Project.city.ilike(like), Project.locality.ilike(like))
        )
    total = await db.scalar(select(func.count()).select_from(Project).where(*where)) or 0
    counts = (
        select(
            Property.project_id,
            func.count().label("units"),
            func.count().filter(live).label("available"),
            func.count().filter(stale).label("stale"),
            func.min(Property.price_amount)
            .filter(live, Property.price_period == "total")
            .label("price_from"),
            func.min(Property.currency).label("currency"),
            func.max(Property.verified_at).label("last_confirmed"),
        )
        .group_by(Property.project_id)
        .subquery()
    )
    leads = (
        select(Property.project_id, func.count(distinct(LeadProperty.lead_id)).label("n"))
        .join(LeadProperty, LeadProperty.property_id == Property.id)
        .group_by(Property.project_id)
        .subquery()
    )
    rows = await db.execute(
        select(Project, counts, leads.c.n)
        .outerjoin(counts, counts.c.project_id == Project.id)
        .outerjoin(leads, leads.c.project_id == Project.id)
        .where(*where)
        .order_by(func.coalesce(leads.c.n, 0).desc(), Project.name)
        .offset((max(1, page) - 1) * size)
        .limit(size)
    )
    return {
        "total": total,
        "page": page,
        "size": size,
        "stale_after_days": evidence.stale_days(),
        "items": [
            {
                "id": str(r.Project.id),
                "name": r.Project.name,
                "developer": r.Project.developer.name if r.Project.developer else None,
                "where": ", ".join(
                    x for x in (r.Project.locality, r.Project.city, r.Project.country) if x
                ),
                "possession": r.Project.possession_date.isoformat()
                if r.Project.possession_date
                else None,
                "registration": r.Project.regulatory_id,
                "units": r.units or 0,
                "available": r.available or 0,
                "needs_confirming": r.stale or 0,
                "price_from": short_price(r.price_from, r.currency) if r.price_from else None,
                "last_confirmed": r.last_confirmed.isoformat() if r.last_confirmed else None,
                "interested_buyers": r.n or 0,
                "demo": r.Project.data_source == "demo",
            }
            for r in rows
        ],
    }


@router.get("/facets")
async def facets(db: Db, _: Annotated[CurrentUser, Depends(require("properties.read"))]) -> dict:
    return await _facets(db)


async def _facets(db: AsyncSession) -> dict[str, Any]:
    rows = (
        await db.execute(
            select(Property.country, Property.city, func.count())
            .group_by(Property.country, Property.city)
            .order_by(Property.country, Property.city)
        )
    ).all()
    countries: dict[str, list[dict[str, Any]]] = {}
    for country, city, n in rows:
        countries.setdefault(country, []).append({"city": city, "count": n})
    types = dict(
        (
            await db.execute(
                select(Property.property_type, func.count()).group_by(Property.property_type)
            )
        ).all()
    )
    return {
        "countries": countries,
        "types": [
            {"value": t, "label": vocab.TYPE_LABELS.get(t, t), "count": types[t]}
            for t in sorted(types)
        ],
        "currencies": sorted(USD_RATES),
        "statuses": vocab.CONSTRUCTION,
        "availability": vocab.AVAILABILITY,
        "total": sum(types.values()),
    }


@router.get("/{property_id}")
async def get_property(
    property_id: uuid.UUID, db: Db, _: Annotated[CurrentUser, Depends(require("properties.read"))]
) -> dict:
    p = await db.get(Property, property_id)
    if p is None:
        raise HTTPException(404, "Property not found")
    medians = await engine.locality_medians(db)
    return engine.detail(p, medians.get((p.city, p.locality, p.area_unit))) | {
        "media": [],
        "id": str(p.id),
    }


class PropertyPatch(BaseModel):
    availability: str | None = None
    price_amount: Decimal | None = Field(None, gt=0)
    construction_status: str | None = None
    possession_date: date | None = None
    description: str | None = Field(None, max_length=4000)


@router.patch("/{property_id}")
async def patch_property(
    property_id: uuid.UUID,
    body: PropertyPatch,
    db: Db,
    user: Annotated[CurrentUser, Depends(require("properties.write"))],
) -> dict:
    p = await db.get(Property, property_id)
    if p is None:
        raise HTTPException(404, "Property not found")
    changes = body.model_dump(exclude_none=True)
    if "availability" in changes and changes["availability"] not in vocab.AVAILABILITY:
        raise HTTPException(422, "Unknown availability")
    if (
        "construction_status" in changes
        and changes["construction_status"] not in vocab.CONSTRUCTION
    ):
        raise HTTPException(422, "Unknown construction status")
    for k, v in changes.items():
        setattr(p, k, v)
    p.verified_at = datetime.now(UTC)  # a staff member just looked at it
    if "price_amount" in changes:
        from app.money import to_inr, to_usd

        p.price_usd = to_usd(p.price_amount, p.currency)
        p.price_inr = to_inr(p.price_amount, p.currency)
    await record(
        db,
        user.member,
        "property.update",
        entity="property",
        entity_id=p.id,
        detail={k: str(v) for k, v in changes.items()},
    )
    await db.commit()
    engine.reset_medians()
    return engine.card(p)


class VerifyIn(BaseModel):
    ids: list[uuid.UUID] = Field([], max_length=500)
    project_id: uuid.UUID | None = None


@router.post("/verify")
async def verify_inventory(
    body: VerifyIn, db: Db, user: Annotated[CurrentUser, Depends(require("properties.write"))]
) -> dict:
    """Staff confirm that price and availability are still right, without changing them."""
    if not body.ids and body.project_id is None:
        raise HTTPException(422, "Choose units or a project")
    stmt = update(Property).values(verified_at=datetime.now(UTC))
    stmt = (
        stmt.where(Property.project_id == body.project_id)
        if body.project_id
        else stmt.where(Property.id.in_(body.ids))
    )
    n = (await db.execute(stmt)).rowcount
    await record(db, user.member, "inventory.verify", entity="property", detail={"units": n})
    await db.commit()
    return {"verified": n}


@router.get("/{property_id}/history")
async def unit_history(
    property_id: uuid.UUID, db: Db, _: Annotated[CurrentUser, Depends(require("properties.read"))]
) -> list[dict]:
    rows = await db.scalars(
        select(UnitHistory)
        .where(UnitHistory.property_id == property_id)
        .order_by(UnitHistory.at.desc())
        .limit(100)
    )
    return [
        {"field": h.field, "from": h.old_value, "to": h.new_value, "at": h.at.isoformat()}
        for h in rows
    ]


class CompareIn(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=2, max_length=3)
    lead_id: uuid.UUID | None = None


@router.post("/compare")
async def compare_route(
    body: CompareIn, db: Db, _: Annotated[CurrentUser, Depends(require("properties.read"))]
) -> dict:
    props = [p for p in [await db.get(Property, i) for i in body.ids] if p]
    if len(props) < 2:
        raise HTTPException(404, "Two of these properties were not found")
    budget = currency = None
    if body.lead_id:
        lead = await db.get(Lead, body.lead_id)
        if lead and lead.preferences:
            budget, currency = lead.preferences.budget_amount, lead.preferences.budget_currency
    return engine.compare(props, budget, currency, await engine.locality_medians(db))


class RecommendIn(BaseModel):
    lead_id: uuid.UUID | None = None
    city: str | None = None
    property_type: str | None = None
    bedrooms: int | None = None
    budget: Decimal | None = None
    currency: str | None = None
    budget_type: str | None = None
    purpose: str | None = None


@router.post("/recommend")
async def recommend_route(
    body: RecommendIn, db: Db, _: Annotated[CurrentUser, Depends(require("properties.read"))]
) -> dict:
    if body.lead_id:
        lead = await db.get(Lead, body.lead_id)
        if lead is None:
            raise HTTPException(404, "Lead not found")
        buyer = crm.buyer_of(lead)
    else:
        buyer = engine.Buyer(
            cities=[body.city] if body.city else [],
            property_types=[body.property_type] if body.property_type else [],
            bedrooms_min=body.bedrooms,
            bedrooms_max=body.bedrooms,
            budget=body.budget,
            currency=body.currency,
            budget_type=body.budget_type or ("preferred" if body.budget else None),
            purpose=body.purpose,
        )
    return await engine.recommend(db, buyer)


# ---------------------------------------------------------------- public website


@public.get("/properties")
async def public_list(
    db: Db,
    c: Annotated[engine.Criteria, Depends(filters)],
    page: int = 1,
    page_size: int = Query(24, le=48),
) -> dict[str, Any]:
    c.data_source = None
    rows, total = await engine.search(db, c, page=max(1, page), page_size=page_size)
    return {"total": total, "page": page, "items": [engine.card(p) for p in rows]}


@public.get("/properties/{code}")
async def public_detail(code: str, db: Db) -> dict[str, Any]:
    p = await db.scalar(select(Property).where(Property.property_code == code.upper()))
    if p is None:
        raise HTTPException(404, "Property not found")
    medians = await engine.locality_medians(db)
    return engine.detail(p, medians.get((p.city, p.locality, p.area_unit)))


@public.get("/facets")
async def public_facets(db: Db) -> dict[str, Any]:
    return await _facets(db)


@public.get("/stats")
async def public_stats(db: Db) -> dict[str, Any]:
    return {
        "properties": await db.scalar(select(func.count()).select_from(Property)) or 0,
        "cities": await db.scalar(select(func.count(distinct(Property.city)))) or 0,
        "countries": await db.scalar(select(func.count(distinct(Property.country)))) or 0,
    }
