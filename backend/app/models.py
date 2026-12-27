"""Every table. Plain string columns hold the closed sets (checked in code, see app/vocab.py),
which keeps migrations simple. JSONB holds lists such as amenities."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base, Tenant, created_col, new_id, now

ID = UUID(as_uuid=True)


def pk() -> Mapped[uuid.UUID]:
    return mapped_column(ID, primary_key=True, default=new_id)


def fk(target: str, *, nullable: bool = True, ondelete: str = "SET NULL") -> Mapped[Any]:
    return mapped_column(ID, ForeignKey(target, ondelete=ondelete), nullable=nullable, index=True)


def updated_col() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), default=now, onupdate=now, nullable=False)


def sa_false() -> Any:
    return text("false")


def jlist() -> Mapped[list[Any]]:
    return mapped_column(JSONB, default=list, nullable=False)


def jdict() -> Mapped[dict[str, Any]]:
    return mapped_column(JSONB, default=dict, nullable=False)


# ---------------------------------------------------------------- workspaces


class Workspace(Base):
    """A client. Its rows are visible only to sessions scoped to it. Created and suspended by
    the operator (app/provision.py) with the owner's connection, never through the API."""

    __tablename__ = "workspaces"
    id: Mapped[uuid.UUID] = pk()
    slug: Mapped[str] = mapped_column(String(48), unique=True)
    company_name: Mapped[str] = mapped_column(String(160))
    agent_name: Mapped[str] = mapped_column(String(60), default="Tara")
    market: Mapped[str] = mapped_column(String(2), default="AE")  # AE US GB AU IN
    timezone: Mapped[str] = mapped_column(String(48), default="Asia/Dubai")
    status: Mapped[str] = mapped_column(String(16), default="active")  # active suspended
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    settings: Mapped[dict[str, Any]] = jdict()
    created_at: Mapped[datetime] = created_col()
    updated_at: Mapped[datetime] = updated_col()


# ---------------------------------------------------------------- team, roles, permissions


class Role(Base):
    __tablename__ = "roles"
    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    label: Mapped[str] = mapped_column(String(64))
    permissions: Mapped[list[str]] = jlist()


class TeamMember(Tenant, Base):
    __tablename__ = "team_members"
    __table_args__ = (UniqueConstraint("workspace_id", "email"),)
    id: Mapped[uuid.UUID] = pk()
    email: Mapped[str] = mapped_column(String(254))
    full_name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(32))
    role: Mapped[str] = mapped_column(ForeignKey("roles.name"), index=True)
    password_hash: Mapped[str | None] = mapped_column(String(255))  # local sign-in only
    auth_user_id: Mapped[uuid.UUID | None] = mapped_column(ID, index=True)  # Supabase Auth
    mfa_secret_enc: Mapped[str | None] = mapped_column(Text)
    mfa_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())
    mfa_last_step: Mapped[int | None] = mapped_column(Integer)  # refuses a replayed code
    session_version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    cities: Mapped[list[str]] = jlist()
    title: Mapped[str | None] = mapped_column(String(80))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_col()


# ---------------------------------------------------------------- properties


class Developer(Tenant, Base):
    __tablename__ = "developers"
    __table_args__ = (UniqueConstraint("workspace_id", "name"),)
    id: Mapped[uuid.UUID] = pk()
    name: Mapped[str] = mapped_column(String(160))
    description: Mapped[str | None] = mapped_column(Text)
    data_source: Mapped[str] = mapped_column(String(16), default="demo", index=True)
    created_at: Mapped[datetime] = created_col()


class Project(Tenant, Base):
    __tablename__ = "projects"
    __table_args__ = (UniqueConstraint("developer_id", "name", "city"),)
    id: Mapped[uuid.UUID] = pk()
    developer_id: Mapped[uuid.UUID] = fk("developers.id", nullable=False, ondelete="CASCADE")
    name: Mapped[str] = mapped_column(String(160))
    country: Mapped[str] = mapped_column(String(64))
    city: Mapped[str] = mapped_column(String(80), index=True)
    locality: Mapped[str | None] = mapped_column(String(120))
    code: Mapped[str | None] = mapped_column(String(40))
    overview: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), default="active", server_default="active")
    possession_date: Mapped[date | None] = mapped_column(Date)
    regulatory_id: Mapped[str | None] = mapped_column(String(80))  # RERA / DLD number
    data_source: Mapped[str] = mapped_column(String(16), default="demo", index=True)
    created_at: Mapped[datetime] = created_col()
    developer: Mapped[Developer] = relationship(lazy="joined")


class Property(Tenant, Base):
    __tablename__ = "properties"
    __table_args__ = (
        UniqueConstraint("workspace_id", "property_code"),
        Index("ix_properties_search", "country", "city", "property_type", "listing_type"),
        Index(
            "ix_properties_location_coordinates",
            "latitude",
            "longitude",
            postgresql_where=text("latitude IS NOT NULL AND longitude IS NOT NULL"),
        ),
    )
    id: Mapped[uuid.UUID] = pk()
    property_code: Mapped[str] = mapped_column(String(40))  # stable external id
    project_id: Mapped[uuid.UUID | None] = fk("projects.id")
    developer_id: Mapped[uuid.UUID | None] = fk("developers.id")
    name: Mapped[str] = mapped_column(String(200))
    country: Mapped[str] = mapped_column(String(64))
    city: Mapped[str] = mapped_column(String(80))
    locality: Mapped[str | None] = mapped_column(String(120), index=True)
    address: Mapped[str | None] = mapped_column(String(300))
    latitude: Mapped[Decimal | None] = mapped_column(Numeric(10, 7))
    longitude: Mapped[Decimal | None] = mapped_column(Numeric(10, 7))
    location_source: Mapped[str | None] = mapped_column(String(32))
    location_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    property_type: Mapped[str] = mapped_column(String(32))
    category: Mapped[str] = mapped_column(String(32))
    listing_type: Mapped[str] = mapped_column(String(8), default="sale")
    price_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    currency: Mapped[str] = mapped_column(String(3))
    price_period: Mapped[str] = mapped_column(String(8), default="total")  # total | month
    price_usd: Mapped[Decimal] = mapped_column(Numeric(18, 2), index=True)
    bedrooms: Mapped[int | None] = mapped_column(Integer)
    bathrooms: Mapped[int | None] = mapped_column(Integer)
    area: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    area_unit: Mapped[str] = mapped_column(String(8), default="sqft")
    carpet_area: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    built_up_area: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    furnishing: Mapped[str | None] = mapped_column(String(24))
    floor: Mapped[int | None] = mapped_column(Integer)
    total_floors: Mapped[int | None] = mapped_column(Integer)
    parking: Mapped[int | None] = mapped_column(Integer)
    construction_status: Mapped[str] = mapped_column(String(24))
    possession_date: Mapped[date | None] = mapped_column(Date)
    availability: Mapped[str] = mapped_column(String(16), default="available", index=True)
    amenities: Mapped[list[str]] = jlist()
    connectivity: Mapped[list[str]] = jlist()
    landmarks: Mapped[list[str]] = jlist()
    lifestyle: Mapped[list[str]] = jlist()
    investment: Mapped[dict[str, Any]] = jdict()
    buyer_profiles: Mapped[list[str]] = jlist()
    description: Mapped[str] = mapped_column(Text, default="")
    features: Mapped[list[str]] = jlist()
    usps: Mapped[list[str]] = jlist()
    advantages: Mapped[list[str]] = jlist()
    disadvantages: Mapped[list[str]] = jlist()
    talking_points: Mapped[list[str]] = jlist()
    tags: Mapped[list[str]] = jlist()
    # release 3 inventory fields
    state: Mapped[str | None] = mapped_column(String(80))
    subtype: Mapped[str | None] = mapped_column(String(60))
    price_min: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    price_max: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    # INR equivalent at the fixed rates in app/money.py, for cross-market search and analytics
    price_inr: Mapped[Decimal | None] = mapped_column(Numeric(20, 2), index=True)
    has_lift: Mapped[bool | None] = mapped_column(Boolean)
    maintenance: Mapped[dict[str, Any]] = jdict()
    legal_status: Mapped[str | None] = mapped_column(String(200))
    rental_potential: Mapped[str | None] = mapped_column(String(24))
    investment_suitability: Mapped[str | None] = mapped_column(String(16))
    neighbourhood_character: Mapped[str | None] = mapped_column(String(16))
    # nearest place per category: [{category, name, place_id, distance_km, synthetic}]
    nearby_facilities: Mapped[list[Any]] = jlist()
    data_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # When staff or an import last confirmed price and availability. Older than the
    # workspace's limit means "not confirmed": the agent will not present it as available.
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    unit_number: Mapped[str | None] = mapped_column(String(40))
    data_source: Mapped[str] = mapped_column(String(16), default="demo", index=True)
    demo_status: Mapped[str | None] = mapped_column(String(80))
    import_batch_id: Mapped[uuid.UUID | None] = fk("import_batches.id")
    created_at: Mapped[datetime] = created_col()
    updated_at: Mapped[datetime] = updated_col()
    project: Mapped[Project | None] = relationship(lazy="joined")
    developer: Mapped[Developer | None] = relationship(lazy="joined")


class NearbyPlace(Tenant, Base):
    """A facility near properties (hospital, school, station...). The demo set is synthetic:
    invented names at invented positions, marked in data_source and demo_status. A PostGIS
    geography column and GiST index (migration 0005) serve radius and nearest searches."""

    __tablename__ = "nearby_places"
    __table_args__ = (
        UniqueConstraint("workspace_id", "place_code"),
        Index("ix_nearby_places_city_category", "city", "category"),
    )
    id: Mapped[uuid.UUID] = pk()
    place_code: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(32), index=True)
    address: Mapped[str | None] = mapped_column(String(300))
    locality: Mapped[str | None] = mapped_column(String(120))
    city: Mapped[str] = mapped_column(String(80))
    country: Mapped[str] = mapped_column(String(64))
    latitude: Mapped[Decimal] = mapped_column(Numeric(10, 7))
    longitude: Mapped[Decimal] = mapped_column(Numeric(10, 7))
    data_source: Mapped[str] = mapped_column(String(16), default="demo", index=True)
    demo_status: Mapped[str | None] = mapped_column(String(120))
    created_at: Mapped[datetime] = created_col()


class PropertyMedia(Tenant, Base):
    __tablename__ = "property_media"
    id: Mapped[uuid.UUID] = pk()
    property_id: Mapped[uuid.UUID] = fk("properties.id", nullable=False, ondelete="CASCADE")
    kind: Mapped[str] = mapped_column(String(16), default="illustration")
    ref: Mapped[str] = mapped_column(String(500))
    caption: Mapped[str | None] = mapped_column(String(200))
    sort: Mapped[int] = mapped_column(Integer, default=0)


# ---------------------------------------------------------------- imports


class ImportBatch(Tenant, Base):
    __tablename__ = "import_batches"
    id: Mapped[uuid.UUID] = pk()
    filenames: Mapped[list[str]] = jlist()
    uploaded_by: Mapped[uuid.UUID | None] = fk("team_members.id")
    status: Mapped[str] = mapped_column(String(16), default="previewed", index=True)
    data_source: Mapped[str] = mapped_column(String(16), default="client")
    mapping: Mapped[dict[str, Any]] = jdict()
    total: Mapped[int] = mapped_column(Integer, default=0)
    valid: Mapped[int] = mapped_column(Integer, default=0)
    invalid: Mapped[int] = mapped_column(Integer, default=0)
    duplicates: Mapped[int] = mapped_column(Integer, default=0)
    new: Mapped[int] = mapped_column(Integer, default=0)
    updates: Mapped[int] = mapped_column(Integer, default=0)
    unchanged: Mapped[int] = mapped_column(Integer, default=0)
    processed: Mapped[int] = mapped_column(Integer, default=0)
    created: Mapped[int] = mapped_column(Integer, default=0)
    updated: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    message: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_col()


class ImportRow(Tenant, Base):
    __tablename__ = "import_rows"
    id: Mapped[uuid.UUID] = pk()
    batch_id: Mapped[uuid.UUID] = fk("import_batches.id", nullable=False, ondelete="CASCADE")
    file_name: Mapped[str] = mapped_column(String(200))
    row_number: Mapped[int] = mapped_column(Integer)
    property_code: Mapped[str | None] = mapped_column(String(40))
    action: Mapped[str] = mapped_column(String(16))  # create update unchanged invalid duplicate
    status: Mapped[str] = mapped_column(
        String(16), default="pending"
    )  # pending done failed skipped
    errors: Mapped[list[str]] = jlist()
    changes: Mapped[list[str]] = jlist()
    data: Mapped[dict[str, Any]] = jdict()
    property_id: Mapped[uuid.UUID | None] = fk("properties.id")


# ---------------------------------------------------------------- CRM


class Lead(Tenant, Base):
    __tablename__ = "leads"
    id: Mapped[uuid.UUID] = pk()
    full_name: Mapped[str | None] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(32), index=True)
    email: Mapped[str | None] = mapped_column(String(254))
    source: Mapped[str] = mapped_column(String(24), default="inbound_call")
    contact_id: Mapped[uuid.UUID | None] = fk("contacts.id")  # kept in step by a trigger
    status: Mapped[str] = mapped_column(String(32), default="new", index=True)
    temperature: Mapped[str] = mapped_column(String(8), default="cold", index=True)
    score: Mapped[int] = mapped_column(Integer, default=0)
    score_factors: Mapped[list[dict[str, Any]]] = jlist()
    assigned_to: Mapped[uuid.UUID | None] = fk("team_members.id")
    next_action: Mapped[str | None] = mapped_column(String(300))
    next_action_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notes: Mapped[str | None] = mapped_column(Text)
    data_source: Mapped[str] = mapped_column(String(16), default="client", index=True)
    last_contact_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Cross-call identity: when this record was matched to a returning buyer, and how.
    identity_method: Mapped[str | None] = mapped_column(String(24))
    language: Mapped[str | None] = mapped_column(String(12))  # the buyer's last spoken language
    identity_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # A record started on a call and later recognised as an existing buyer points here. It is
    # kept (never deleted) for the audit trail and hidden from the lead list.
    merged_into_id: Mapped[uuid.UUID | None] = mapped_column(
        ID, ForeignKey("leads.id", ondelete="SET NULL"), index=True
    )
    created_at: Mapped[datetime] = created_col()
    updated_at: Mapped[datetime] = updated_col()
    preferences: Mapped[BuyerPreferences | None] = relationship(
        lazy="joined", uselist=False, cascade="all, delete-orphan"
    )
    agent: Mapped[TeamMember | None] = relationship(lazy="joined")


class BuyerPreferences(Tenant, Base):
    __tablename__ = "buyer_preferences"
    lead_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("leads.id", ondelete="CASCADE"), primary_key=True
    )
    countries: Mapped[list[str]] = jlist()
    cities: Mapped[list[str]] = jlist()
    localities: Mapped[list[str]] = jlist()
    property_types: Mapped[list[str]] = jlist()
    listing_type: Mapped[str | None] = mapped_column(String(8))
    bedrooms_min: Mapped[int | None] = mapped_column(Integer)
    bedrooms_max: Mapped[int | None] = mapped_column(Integer)
    area_min: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    area_unit: Mapped[str | None] = mapped_column(String(8))
    budget_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    budget_currency: Mapped[str | None] = mapped_column(String(3))
    budget_type: Mapped[str | None] = mapped_column(String(12))
    stretch_pct: Mapped[int | None] = mapped_column(Integer)
    # budget shape (release 3): range floor, down payment, what the budget covers, segment
    budget_min: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    down_payment_pct: Mapped[int | None] = mapped_column(Integer)
    down_payment_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    budget_includes_charges: Mapped[bool | None] = mapped_column(Boolean)
    budget_segment: Mapped[str | None] = mapped_column(String(16))  # affordable | luxury
    purpose: Mapped[str | None] = mapped_column(String(24))
    timeline_months: Mapped[int | None] = mapped_column(Integer)
    timeline_text: Mapped[str | None] = mapped_column(String(120))
    financing: Mapped[str | None] = mapped_column(String(24))
    decision_makers: Mapped[str | None] = mapped_column(String(200))
    decision_makers_involved: Mapped[bool | None] = mapped_column(Boolean)
    amenities: Mapped[list[str]] = jlist()
    lifestyle: Mapped[list[str]] = jlist()
    family_size: Mapped[int | None] = mapped_column(Integer)
    readiness: Mapped[str | None] = mapped_column(String(24))
    site_visit_interest: Mapped[bool | None] = mapped_column(Boolean)
    updated_at: Mapped[datetime] = updated_col()


class LeadEvent(Tenant, Base):
    __tablename__ = "lead_events"
    id: Mapped[uuid.UUID] = pk()
    lead_id: Mapped[uuid.UUID] = fk("leads.id", nullable=False, ondelete="CASCADE")
    kind: Mapped[str] = mapped_column(String(24), index=True)
    category: Mapped[str | None] = mapped_column(String(32))
    detail: Mapped[str] = mapped_column(Text, default="")
    property_id: Mapped[uuid.UUID | None] = fk("properties.id")
    call_id: Mapped[uuid.UUID | None] = fk("calls.id")
    actor: Mapped[str] = mapped_column(String(80), default="system")
    created_at: Mapped[datetime] = created_col()


class LeadProperty(Tenant, Base):
    __tablename__ = "lead_properties"
    lead_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("leads.id", ondelete="CASCADE"), primary_key=True
    )
    property_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("properties.id", ondelete="CASCADE"), primary_key=True
    )
    relation: Mapped[str] = mapped_column(String(16), primary_key=True)
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_col()
    property: Mapped[Property] = relationship(lazy="joined")


class FollowUp(Tenant, Base):
    __tablename__ = "follow_ups"
    id: Mapped[uuid.UUID] = pk()
    lead_id: Mapped[uuid.UUID] = fk("leads.id", nullable=False, ondelete="CASCADE")
    kind: Mapped[str] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    preferred_time: Mapped[str | None] = mapped_column(String(120))
    note: Mapped[str | None] = mapped_column(Text)
    assigned_to: Mapped[uuid.UUID | None] = fk("team_members.id")
    created_by: Mapped[str] = mapped_column(String(80), default="ai")
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_col()


# ---------------------------------------------------------------- calls


class Call(Tenant, Base):
    __tablename__ = "calls"
    __table_args__ = (UniqueConstraint("workspace_id", "provider", "external_call_id"),)
    id: Mapped[uuid.UUID] = pk()
    provider: Mapped[str] = mapped_column(String(24), default="dograh")  # dograh simulated
    external_call_id: Mapped[str] = mapped_column(String(120))
    lead_id: Mapped[uuid.UUID | None] = fk("leads.id", ondelete="SET NULL")
    channel: Mapped[str] = mapped_column(String(16), default="web")  # web phone simulated
    status: Mapped[str] = mapped_column(String(16), default="in_progress", index=True)
    caller_number: Mapped[str | None] = mapped_column(String(32))
    started_at: Mapped[datetime] = created_col()
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_seconds: Mapped[int | None] = mapped_column(Integer)
    ended_reason: Mapped[str | None] = mapped_column(String(80))
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    transcript: Mapped[str | None] = mapped_column(Text)
    sim_state: Mapped[dict[str, Any]] = jdict()
    # Conversation engine state (app/engine/context.py): language, presented properties, what
    # was asked, decisions, and the post-call audit of unsupported claims.
    state: Mapped[dict[str, Any]] = jdict()
    direction: Mapped[str] = mapped_column(String(12), default="inbound")
    called_number: Mapped[str | None] = mapped_column(String(32))
    workflow_id: Mapped[str | None] = mapped_column(String(64))  # the Dograh agent that answered
    disclosure_given_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    recording_consent: Mapped[str] = mapped_column(String(16), default="not_requested")
    transcript_status: Mapped[str] = mapped_column(String(16), default="none")
    language: Mapped[str | None] = mapped_column(String(12))
    client_ip: Mapped[str | None] = mapped_column(String(64))
    data_source: Mapped[str] = mapped_column(String(16), default="client", index=True)
    lead: Mapped[Lead | None] = relationship(lazy="joined")


class CallSummary(Tenant, Base):
    __tablename__ = "call_summaries"
    call_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("calls.id", ondelete="CASCADE"), primary_key=True
    )
    summary: Mapped[str] = mapped_column(Text, default="")
    structured: Mapped[dict[str, Any]] = jdict()
    source: Mapped[str] = mapped_column(String(24), default="backend")
    created_at: Mapped[datetime] = created_col()


class ToolCall(Tenant, Base):
    __tablename__ = "tool_calls"
    __table_args__ = (UniqueConstraint("workspace_id", "external_call_id", "tool_call_id"),)
    id: Mapped[uuid.UUID] = pk()
    external_call_id: Mapped[str] = mapped_column(String(120), index=True)
    tool_call_id: Mapped[str] = mapped_column(String(200))
    tool_name: Mapped[str] = mapped_column(String(64), index=True)
    arguments: Mapped[dict[str, Any]] = jdict()
    result: Mapped[dict[str, Any]] = jdict()
    ok: Mapped[bool] = mapped_column(Boolean, default=True)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = created_col()


# ---------------------------------------------------------------- site visits


class VisitSlot(Tenant, Base):
    __tablename__ = "visit_slots"
    __table_args__ = (UniqueConstraint("project_id", "starts_at"),)
    id: Mapped[uuid.UUID] = pk()
    project_id: Mapped[uuid.UUID] = fk("projects.id", nullable=False, ondelete="CASCADE")
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    capacity: Mapped[int] = mapped_column(Integer, default=2)
    booked: Mapped[int] = mapped_column(Integer, default=0)
    synthetic: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())


class SiteVisit(Tenant, Base):
    __tablename__ = "site_visits"
    id: Mapped[uuid.UUID] = pk()
    lead_id: Mapped[uuid.UUID] = fk("leads.id", nullable=False, ondelete="CASCADE")
    property_id: Mapped[uuid.UUID | None] = fk("properties.id")
    project_id: Mapped[uuid.UUID | None] = fk("projects.id")
    slot_id: Mapped[uuid.UUID | None] = fk("visit_slots.id")
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    # requested confirmed completed reschedule_requested no_show cancelled
    status: Mapped[str] = mapped_column(String(24), default="requested", index=True)
    # Written only by a signed-in staff member; a database trigger refuses anything else.
    confirmed_by_user_id: Mapped[uuid.UUID | None] = fk("team_members.id", ondelete="RESTRICT")
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    requested_slot_id: Mapped[uuid.UUID | None] = fk("visit_slots.id")  # a reschedule asked for
    assigned_to: Mapped[uuid.UUID | None] = fk("team_members.id")
    notes: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(String(80), default="ai")
    # A booking made in demo mode: never a real appointment, and labelled so everywhere.
    demo_booking: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())
    data_source: Mapped[str] = mapped_column(String(16), default="client", index=True)
    created_at: Mapped[datetime] = created_col()
    updated_at: Mapped[datetime] = updated_col()
    lead: Mapped[Lead] = relationship(lazy="joined")
    property: Mapped[Property | None] = relationship(lazy="joined")
    requested_slot: Mapped[VisitSlot | None] = relationship(
        lazy="joined", foreign_keys="SiteVisit.requested_slot_id", viewonly=True
    )
    confirmer: Mapped[TeamMember | None] = relationship(
        lazy="joined", foreign_keys="SiteVisit.confirmed_by_user_id", viewonly=True
    )
    agent: Mapped[TeamMember | None] = relationship(
        lazy="joined", foreign_keys="SiteVisit.assigned_to"
    )


class VisitOffer(Tenant, Base):
    """A visit talked about on a call before any time was chosen. Not a visit."""

    __tablename__ = "visit_offers"
    id: Mapped[uuid.UUID] = pk()
    lead_id: Mapped[uuid.UUID] = fk("leads.id", nullable=False, ondelete="CASCADE")
    property_id: Mapped[uuid.UUID | None] = fk("properties.id")
    call_id: Mapped[uuid.UUID | None] = fk("calls.id")
    response: Mapped[str] = mapped_column(String(12))  # offered accepted declined booked
    created_at: Mapped[datetime] = created_col()
    updated_at: Mapped[datetime] = updated_col()


class VisitStatusHistory(Tenant, Base):
    """Every status a visit had. Written by the database trigger, not the application."""

    __tablename__ = "visit_status_history"
    id: Mapped[uuid.UUID] = mapped_column(
        ID, primary_key=True, default=new_id, server_default=text("gen_random_uuid()")
    )
    visit_id: Mapped[uuid.UUID] = fk("site_visits.id", nullable=False, ondelete="CASCADE")
    from_status: Mapped[str | None] = mapped_column(String(24))
    to_status: Mapped[str] = mapped_column(String(24))
    user_id: Mapped[uuid.UUID | None] = mapped_column(ID)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now, server_default=text("now()"), nullable=False
    )


# ---------------------------------------------------------------- system


class Setting(Tenant, Base):
    """The table's primary key is (workspace_id, key). The mapper uses `key` alone because a
    session only ever sees one workspace."""

    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = updated_col()


class AuditLog(Tenant, Base):
    __tablename__ = "audit_log"
    id: Mapped[uuid.UUID] = pk()
    actor_id: Mapped[uuid.UUID | None] = fk("team_members.id")
    actor_label: Mapped[str] = mapped_column(String(120))
    action: Mapped[str] = mapped_column(String(64), index=True)
    entity: Mapped[str | None] = mapped_column(String(32))
    entity_id: Mapped[str | None] = mapped_column(String(64))
    detail: Mapped[dict[str, Any]] = jdict()
    ip: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = created_col()


# ---------------------------------------------------------------- buyer memory


class BuyerRequirement(Tenant, Base):
    """One thing the buyer needs, with how much it matters and where it came from. A change
    never overwrites: the old row is marked superseded and points at its replacement."""

    __tablename__ = "buyer_requirements"
    __table_args__ = (Index("ix_buyer_requirements_active", "lead_id", "key", "status"),)
    id: Mapped[uuid.UUID] = pk()
    lead_id: Mapped[uuid.UUID] = fk("leads.id", nullable=False, ondelete="CASCADE")
    key: Mapped[str] = mapped_column(String(40))
    value: Mapped[Any] = mapped_column(JSONB)
    label: Mapped[str] = mapped_column(String(300), default="")
    priority: Mapped[str] = mapped_column(String(16), default="strong")
    source: Mapped[str] = mapped_column(String(16), default="explicit")
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)
    note: Mapped[str | None] = mapped_column(String(500))
    call_id: Mapped[uuid.UUID | None] = fk("calls.id")
    actor: Mapped[str] = mapped_column(String(80), default="ai")
    superseded_by: Mapped[uuid.UUID | None] = mapped_column(ID)
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_col()


# ---------------------------------------------------------------- knowledge


class KnowledgeDocument(Tenant, Base):
    """A source of company or project facts. Only verified documents are used as evidence."""

    __tablename__ = "knowledge_documents"
    id: Mapped[uuid.UUID] = pk()
    title: Mapped[str] = mapped_column(String(200))
    doc_type: Mapped[str] = mapped_column(String(24), default="other", index=True)
    category: Mapped[str | None] = mapped_column(String(48))
    source: Mapped[str] = mapped_column(String(300), default="upload")
    file_name: Mapped[str | None] = mapped_column(String(200))
    version: Mapped[int] = mapped_column(Integer, default=1)
    content_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    property_id: Mapped[uuid.UUID | None] = fk("properties.id")
    project_id: Mapped[uuid.UUID | None] = fk("projects.id")
    city: Mapped[str | None] = mapped_column(String(80))
    locality: Mapped[str | None] = mapped_column(String(120))
    review_by: Mapped[date | None] = mapped_column(Date)
    uploaded_by: Mapped[uuid.UUID | None] = fk("team_members.id")
    verified_by: Mapped[uuid.UUID | None] = fk("team_members.id")
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    verification_note: Mapped[str | None] = mapped_column(Text)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    # The extracted text, page by page ([[page, text], ...]), so re-indexing is exact.
    pages: Mapped[list[Any]] = jlist()
    indexed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_col()
    updated_at: Mapped[datetime] = updated_col()


class KnowledgeChunk(Tenant, Base):
    __tablename__ = "knowledge_chunks"
    id: Mapped[uuid.UUID] = pk()
    document_id: Mapped[uuid.UUID] = fk(
        "knowledge_documents.id", nullable=False, ondelete="CASCADE"
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    section: Mapped[str | None] = mapped_column(String(200))
    page: Mapped[int | None] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    terms: Mapped[dict[str, Any]] = jdict()  # term -> count, for BM25
    length: Mapped[int] = mapped_column(Integer, default=0)
    # The chunk's embedding as JSON, used when pgvector is not installed (the `embedding`
    # vector column, added by migration 0006 when it is, is not mapped here).
    embedding_json: Mapped[list[float] | None] = mapped_column(JSONB)


class KnowledgeVerification(Tenant, Base):
    """Every review decision on a document, so the verification history is visible."""

    __tablename__ = "knowledge_verifications"
    id: Mapped[uuid.UUID] = pk()
    document_id: Mapped[uuid.UUID] = fk(
        "knowledge_documents.id", nullable=False, ondelete="CASCADE"
    )
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))
    note: Mapped[str | None] = mapped_column(Text)
    actor_id: Mapped[uuid.UUID | None] = fk("team_members.id")
    actor_label: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = created_col()


# ---------------------------------------------------------------- handoff and notifications


class TransferEvent(Tenant, Base):
    __tablename__ = "transfer_events"
    id: Mapped[uuid.UUID] = pk()
    call_id: Mapped[uuid.UUID | None] = fk("calls.id")
    lead_id: Mapped[uuid.UUID | None] = fk("leads.id")
    reason: Mapped[str] = mapped_column(String(500))
    category: Mapped[str | None] = mapped_column(String(32))
    # requested -> forwarding (the voice platform began it) -> transferred | failed; or callback
    status: Mapped[str] = mapped_column(String(16), default="requested", index=True)
    destination: Mapped[str | None] = mapped_column(String(64))
    context: Mapped[dict[str, Any]] = jdict()
    follow_up_id: Mapped[uuid.UUID | None] = fk("follow_ups.id")
    detail: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_col()
    updated_at: Mapped[datetime] = updated_col()


class Notification(Tenant, Base):
    """Something the team should see (visit requested, handoff, unanswered question)."""

    __tablename__ = "notifications"
    id: Mapped[uuid.UUID] = pk()
    kind: Mapped[str] = mapped_column(String(32), index=True)
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text, default="")
    lead_id: Mapped[uuid.UUID | None] = fk("leads.id")
    assigned_to: Mapped[uuid.UUID | None] = fk("team_members.id")
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivered: Mapped[str | None] = mapped_column(String(32))  # webhook delivery result
    created_at: Mapped[datetime] = created_col()


# ---------------------------------------------------------------- integrations


class Integration(Tenant, Base):
    """One provider's settings in one workspace. Secrets are encrypted per workspace
    (app/secretbox.py) and never returned; `hints` holds the last four characters."""

    __tablename__ = "integrations"
    __table_args__ = (UniqueConstraint("workspace_id", "provider"),)
    id: Mapped[uuid.UUID] = pk()
    provider: Mapped[str] = mapped_column(String(32))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    config: Mapped[dict[str, Any]] = jdict()
    secrets: Mapped[dict[str, Any]] = jdict()  # field -> ciphertext
    hints: Mapped[dict[str, Any]] = jdict()  # field -> last four characters
    # not_configured configuration_required connected healthy degraded
    # authentication_failed quota_exhausted temporarily_unavailable
    state: Mapped[str] = mapped_column(String(32), default="not_configured")
    detail: Mapped[str | None] = mapped_column(Text)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    info: Mapped[dict[str, Any]] = jdict()  # what the last test learned (no secrets)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_ok_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[str | None] = mapped_column(String(120))
    updated_at: Mapped[datetime] = updated_col()


class IntegrationRun(Tenant, Base):
    """History of every connect, sync, verify, test and assistant update."""

    __tablename__ = "integration_runs"
    id: Mapped[uuid.UUID] = pk()
    integration: Mapped[str] = mapped_column(String(32), index=True)
    action: Mapped[str] = mapped_column(String(32))
    ok: Mapped[bool] = mapped_column(Boolean, default=False)
    actor: Mapped[str] = mapped_column(String(120))
    summary: Mapped[dict[str, Any]] = jdict()
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = created_col()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# ---------------------------------------------------------------- scenarios (decision engine)


class Scenario(Tenant, Base):
    """One executable real-estate scenario: a situation, what the engine must decide, and the
    automated test that proves it. Generated scenarios and staff-edited ones share this table;
    every edit makes a new version (scenario_versions)."""

    __tablename__ = "scenarios"
    __table_args__ = (
        UniqueConstraint("workspace_id", "code"),
        Index("ix_scenarios_category_active", "category", "active"),
    )
    id: Mapped[uuid.UUID] = pk()
    code: Mapped[str] = mapped_column(String(32))
    category: Mapped[str] = mapped_column(String(40))
    subcategory: Mapped[str] = mapped_column(String(60))
    title: Mapped[str] = mapped_column(String(200))
    utterance: Mapped[str] = mapped_column(Text)
    alternatives: Mapped[list[str]] = jlist()
    intent: Mapped[str] = mapped_column(String(40), index=True)
    context: Mapped[dict[str, Any]] = jdict()  # context requirements + preconditions (state)
    conditions: Mapped[list[Any]] = jlist()  # decision conditions
    branches: Mapped[list[Any]] = jlist()
    required_data: Mapped[list[str]] = jlist()
    tools: Mapped[list[str]] = jlist()
    expected: Mapped[dict[str, Any]] = jdict()  # outcome, checks
    evidence: Mapped[list[str]] = jlist()
    crm_updates: Mapped[list[str]] = jlist()
    memory_updates: Mapped[list[str]] = jlist()
    fallback: Mapped[str] = mapped_column(Text, default="")
    test: Mapped[dict[str, Any]] = jdict()  # how the automated test runs it
    signature: Mapped[str] = mapped_column(String(64), index=True)  # meaning, not wording
    version: Mapped[int] = mapped_column(Integer, default=1)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    source: Mapped[str] = mapped_column(String(16), default="generated")
    last_result: Mapped[str | None] = mapped_column(String(8))  # pass | fail | error
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[str | None] = mapped_column(String(120))
    created_at: Mapped[datetime] = created_col()
    updated_at: Mapped[datetime] = updated_col()


class ScenarioVersion(Tenant, Base):
    __tablename__ = "scenario_versions"
    id: Mapped[uuid.UUID] = pk()
    scenario_id: Mapped[uuid.UUID] = fk("scenarios.id", nullable=False, ondelete="CASCADE")
    version: Mapped[int] = mapped_column(Integer)
    data: Mapped[dict[str, Any]] = jdict()
    changed_by: Mapped[str] = mapped_column(String(120))
    changed_at: Mapped[datetime] = created_col()


class ScenarioRun(Tenant, Base):
    __tablename__ = "scenario_runs"
    id: Mapped[uuid.UUID] = pk()
    actor: Mapped[str] = mapped_column(String(120))
    scope: Mapped[dict[str, Any]] = jdict()
    total: Mapped[int] = mapped_column(Integer, default=0)
    passed: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    errored: Mapped[int] = mapped_column(Integer, default=0)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    summary: Mapped[dict[str, Any]] = jdict()
    started_at: Mapped[datetime] = created_col()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ScenarioResult(Tenant, Base):
    """Execution log: one row per scenario per run."""

    __tablename__ = "scenario_results"
    id: Mapped[uuid.UUID] = pk()
    run_id: Mapped[uuid.UUID] = fk("scenario_runs.id", nullable=False, ondelete="CASCADE")
    scenario_id: Mapped[uuid.UUID] = fk("scenarios.id", nullable=False, ondelete="CASCADE")
    result: Mapped[str] = mapped_column(String(8))
    detail: Mapped[dict[str, Any]] = jdict()
    ms: Mapped[int] = mapped_column(Integer, default=0)


# ---------------------------------------------------------------- RAG


class RagModel(Tenant, Base):
    """The embedding model used for vector retrieval. The default is trained on the verified
    knowledge corpus itself (TF-IDF + truncated SVD, 'LSA'); no external model is downloaded.
    The vectors live in knowledge_chunks.embedding (pgvector, migration 0006)."""

    __tablename__ = "rag_models"
    id: Mapped[uuid.UUID] = pk()
    name: Mapped[str] = mapped_column(String(60))
    dims: Mapped[int] = mapped_column(Integer)
    vocabulary: Mapped[dict[str, Any]] = jdict()  # term -> [index, idf]
    components: Mapped[bytes] = mapped_column(LargeBinary)  # float32 matrix, terms x dims
    chunks: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = created_col()


class EvidenceRecord(Tenant, Base):
    """What a retrieval answered with: question, passages cited, confidence, and whether the
    answer was given or withheld (fail-closed)."""

    __tablename__ = "evidence_records"
    id: Mapped[uuid.UUID] = pk()
    external_call_id: Mapped[str | None] = mapped_column(String(120), index=True)
    question: Mapped[str] = mapped_column(Text)
    decision: Mapped[str] = mapped_column(String(16))  # answered | withheld | conflict
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    passages: Mapped[list[Any]] = jlist()
    problems: Mapped[list[str]] = jlist()
    created_at: Mapped[datetime] = created_col()


# ---------------------------------------------------------------- lead scoring


class LeadScore(Tenant, Base):
    """Every score a lead received, with the evidence per factor and the model version."""

    __tablename__ = "lead_scores"
    id: Mapped[uuid.UUID] = pk()
    lead_id: Mapped[uuid.UUID] = fk("leads.id", nullable=False, ondelete="CASCADE")
    score: Mapped[int] = mapped_column(Integer)
    category: Mapped[str] = mapped_column(String(8))
    factors: Mapped[list[Any]] = jlist()
    model_version: Mapped[str] = mapped_column(String(24))
    created_at: Mapped[datetime] = created_col()


# ---------------------------------------------------------------- contacts, consents, pipeline


class Contact(Tenant, Base):
    """A person, however many enquiries (leads) they make."""

    __tablename__ = "contacts"
    id: Mapped[uuid.UUID] = mapped_column(
        ID, primary_key=True, default=new_id, server_default=text("gen_random_uuid()")
    )
    full_name: Mapped[str | None] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now, server_default=text("now()"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=now,
        onupdate=now,
        server_default=text("now()"),
        nullable=False,
    )


class ContactPoint(Tenant, Base):
    """A phone number or email address, unique inside a workspace."""

    __tablename__ = "contact_points"
    __table_args__ = (UniqueConstraint("workspace_id", "kind", "value"),)
    id: Mapped[uuid.UUID] = mapped_column(
        ID, primary_key=True, default=new_id, server_default=text("gen_random_uuid()")
    )
    contact_id: Mapped[uuid.UUID] = fk("contacts.id", nullable=False, ondelete="CASCADE")
    kind: Mapped[str] = mapped_column(String(12))  # phone email
    value: Mapped[str] = mapped_column(String(254))  # digits only, or lower-case email
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now, server_default=text("now()"), nullable=False
    )


class Consent(Tenant, Base):
    """What a person agreed to or refused, with the evidence. The newest row per kind wins."""

    __tablename__ = "consents"
    __table_args__ = (Index("ix_consents_lookup", "contact_id", "kind", "created_at"),)
    id: Mapped[uuid.UUID] = pk()
    contact_id: Mapped[uuid.UUID | None] = fk("contacts.id", ondelete="CASCADE")
    lead_id: Mapped[uuid.UUID | None] = fk("leads.id")
    call_id: Mapped[uuid.UUID | None] = fk("calls.id")
    kind: Mapped[str] = mapped_column(String(24))  # recording transcription email whatsapp sms call
    status: Mapped[str] = mapped_column(String(12))  # granted denied withdrawn
    market: Mapped[str | None] = mapped_column(String(2))
    method: Mapped[str] = mapped_column(String(24))  # spoken staff message import
    evidence: Mapped[str | None] = mapped_column(Text)
    recorded_by: Mapped[str] = mapped_column(String(120), default="system")
    created_at: Mapped[datetime] = created_col()


class LeadSource(Tenant, Base):
    __tablename__ = "lead_sources"
    __table_args__ = (UniqueConstraint("workspace_id", "key"),)
    id: Mapped[uuid.UUID] = pk()
    key: Mapped[str] = mapped_column(String(24))
    label: Mapped[str] = mapped_column(String(80))
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Pipeline(Tenant, Base):
    __tablename__ = "pipelines"
    __table_args__ = (UniqueConstraint("workspace_id", "name"),)
    id: Mapped[uuid.UUID] = pk()
    name: Mapped[str] = mapped_column(String(80))
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = created_col()


class PipelineStage(Tenant, Base):
    __tablename__ = "pipeline_stages"
    __table_args__ = (UniqueConstraint("pipeline_id", "key"),)
    id: Mapped[uuid.UUID] = pk()
    pipeline_id: Mapped[uuid.UUID] = fk("pipelines.id", nullable=False, ondelete="CASCADE")
    key: Mapped[str] = mapped_column(String(32))
    label: Mapped[str] = mapped_column(String(80))
    position: Mapped[int] = mapped_column(Integer)
    outcome: Mapped[str] = mapped_column(String(8), default="open")  # open won lost


class Deal(Tenant, Base):
    """A negotiation for one unit. Opened and moved by staff only."""

    __tablename__ = "deals"
    id: Mapped[uuid.UUID] = pk()
    lead_id: Mapped[uuid.UUID] = fk("leads.id", nullable=False, ondelete="CASCADE")
    property_id: Mapped[uuid.UUID | None] = fk("properties.id")
    pipeline_id: Mapped[uuid.UUID] = fk("pipelines.id", nullable=False, ondelete="RESTRICT")
    stage_id: Mapped[uuid.UUID] = fk("pipeline_stages.id", nullable=False, ondelete="RESTRICT")
    title: Mapped[str] = mapped_column(String(200))
    amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    currency: Mapped[str | None] = mapped_column(String(3))
    expected_close: Mapped[date | None] = mapped_column(Date)
    owner_id: Mapped[uuid.UUID | None] = fk("team_members.id")
    lost_reason: Mapped[str | None] = mapped_column(String(300))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_col()
    updated_at: Mapped[datetime] = updated_col()
    lead: Mapped[Lead] = relationship(lazy="joined")
    property: Mapped[Property | None] = relationship(lazy="joined")
    stage: Mapped[PipelineStage] = relationship(lazy="joined")


class Meeting(Tenant, Base):
    """An office, video or phone meeting arranged by staff (site visits have their own table)."""

    __tablename__ = "meetings"
    id: Mapped[uuid.UUID] = pk()
    lead_id: Mapped[uuid.UUID] = fk("leads.id", nullable=False, ondelete="CASCADE")
    kind: Mapped[str] = mapped_column(String(12), default="office")  # office video phone
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    location: Mapped[str | None] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(12), default="planned")  # planned held cancelled
    notes: Mapped[str | None] = mapped_column(Text)
    owner_id: Mapped[uuid.UUID | None] = fk("team_members.id")
    created_at: Mapped[datetime] = created_col()


class UnitHistory(Tenant, Base):
    """Every price and availability a unit had. Written by a database trigger."""

    __tablename__ = "unit_history"
    __table_args__ = (Index("ix_unit_history_property_at", "property_id", "at"),)
    id: Mapped[uuid.UUID] = mapped_column(
        ID, primary_key=True, default=new_id, server_default=text("gen_random_uuid()")
    )
    property_id: Mapped[uuid.UUID] = fk("properties.id", nullable=False, ondelete="CASCADE")
    field: Mapped[str] = mapped_column(String(16))  # price availability possession
    old_value: Mapped[str | None] = mapped_column(String(60))
    new_value: Mapped[str | None] = mapped_column(String(60))
    user_id: Mapped[uuid.UUID | None] = mapped_column(ID)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now, server_default=text("now()"), nullable=False
    )


# ---------------------------------------------------------------- LLM gateway


class LlmKey(Tenant, Base):
    """One API key for one provider. Any number may be added; order is `priority`."""

    __tablename__ = "llm_keys"
    __table_args__ = (Index("ix_llm_keys_pick", "provider", "enabled", "priority"),)
    id: Mapped[uuid.UUID] = pk()
    provider: Mapped[str] = mapped_column(String(32))  # groq gemini openai custom
    name: Mapped[str] = mapped_column(String(80))
    secret_enc: Mapped[str] = mapped_column(Text)
    last4: Mapped[str] = mapped_column(String(4), default="")
    fingerprint: Mapped[str] = mapped_column(String(64))  # keyed hash: spots the same key twice
    base_url: Mapped[str | None] = mapped_column(String(300))  # custom providers
    model: Mapped[str | None] = mapped_column(String(120))  # overrides the route's model
    # Keys of one account share its quota. Giving them the same group makes the gateway treat
    # a quota error on one as an error on all, instead of trying each in turn.
    quota_group: Mapped[str | None] = mapped_column(String(60))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    priority: Mapped[int] = mapped_column(Integer, default=100)
    # untested healthy degraded rate_limited quota_exhausted authentication_failed
    # temporarily_unavailable
    health: Mapped[str] = mapped_column(String(32), default="untested")
    failures: Mapped[int] = mapped_column(Integer, default=0)  # consecutive, for the breaker
    cooldown_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_failure_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_class: Mapped[str | None] = mapped_column(String(32))
    last_error: Mapped[str | None] = mapped_column(String(400))
    limits: Mapped[dict[str, Any]] = jdict()  # rate-limit headers the provider last sent
    success_count: Mapped[int] = mapped_column(Integer, default=0)
    failure_count: Mapped[int] = mapped_column(Integer, default=0)
    rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str | None] = mapped_column(String(120))
    created_at: Mapped[datetime] = created_col()
    updated_at: Mapped[datetime] = updated_col()


class LlmRequest(Tenant, Base):
    """One request to the gateway. The unique idempotency key stops a repeated request from
    being sent (and charged) twice."""

    __tablename__ = "llm_requests"
    __table_args__ = (UniqueConstraint("workspace_id", "idempotency_key"),)
    id: Mapped[uuid.UUID] = pk()
    task: Mapped[str] = mapped_column(String(40), index=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(12), default="running")  # running ok failed
    provider: Mapped[str | None] = mapped_column(String(32))
    model: Mapped[str | None] = mapped_column(String(120))
    key_id: Mapped[uuid.UUID | None] = fk("llm_keys.id")
    attempts: Mapped[list[Any]] = jlist()  # provider, model, key name, result, class, ms
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # only with idempotency key
    error: Mapped[str | None] = mapped_column(String(400))
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now, nullable=False, index=True
    )


# ---------------------------------------------------------------- inbound webhooks and tokens


class ApiToken(Tenant, Base):
    """A token a provider uses to call ESTARA. Only its SHA-256 is stored."""

    __tablename__ = "api_tokens"
    __table_args__ = (UniqueConstraint("token_hash"),)
    id: Mapped[uuid.UUID] = pk()
    kind: Mapped[str] = mapped_column(String(16))  # dograh tts whatsapp sms
    token_hash: Mapped[str] = mapped_column(String(64))
    last4: Mapped[str] = mapped_column(String(4))
    created_by: Mapped[str | None] = mapped_column(String(120))
    created_at: Mapped[datetime] = created_col()
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WebhookInbox(Tenant, Base):
    """Every provider webhook, once. A repeated delivery finds its row and is not re-applied."""

    __tablename__ = "webhook_inbox"
    __table_args__ = (UniqueConstraint("workspace_id", "provider", "event_key"),)
    id: Mapped[uuid.UUID] = pk()
    provider: Mapped[str] = mapped_column(String(24))
    event_key: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(12), default="received")  # received done failed
    payload: Mapped[dict[str, Any]] = jdict()
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    deliveries: Mapped[int] = mapped_column(Integer, default=1)
    error: Mapped[str | None] = mapped_column(String(400))
    next_try_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime] = created_col()
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# ---------------------------------------------------------------- recordings and intelligence


class CallRecording(Tenant, Base):
    __tablename__ = "call_recordings"
    __table_args__ = (UniqueConstraint("call_id"),)
    id: Mapped[uuid.UUID] = pk()
    call_id: Mapped[uuid.UUID] = fk("calls.id", nullable=False, ondelete="CASCADE")
    lead_id: Mapped[uuid.UUID | None] = fk("leads.id")
    # not_enabled consent_missing pending not_supplied available failed deleted
    status: Mapped[str] = mapped_column(String(20), default="not_enabled", index=True)
    detail: Mapped[str | None] = mapped_column(String(300))
    consent_id: Mapped[uuid.UUID | None] = fk("consents.id")
    storage_key: Mapped[str | None] = mapped_column(String(300))
    content_type: Mapped[str | None] = mapped_column(String(60))
    bytes: Mapped[int | None] = mapped_column(Integer)
    sha256: Mapped[str | None] = mapped_column(String(64))
    duration_seconds: Mapped[int | None] = mapped_column(Integer)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_col()


class TranscriptSegment(Tenant, Base):
    __tablename__ = "transcript_segments"
    __table_args__ = (UniqueConstraint("call_id", "position"),)
    id: Mapped[uuid.UUID] = pk()
    call_id: Mapped[uuid.UUID] = fk("calls.id", nullable=False, ondelete="CASCADE")
    position: Mapped[int] = mapped_column(Integer)
    speaker: Mapped[str] = mapped_column(String(12))  # customer agent
    text: Mapped[str] = mapped_column(Text)
    at_seconds: Mapped[float | None] = mapped_column(Float)  # from the start of the call


class Concern(Tenant, Base):
    """Something the buyer worried about, in their own words."""

    __tablename__ = "concerns"
    id: Mapped[uuid.UUID] = pk()
    lead_id: Mapped[uuid.UUID] = fk("leads.id", nullable=False, ondelete="CASCADE")
    call_id: Mapped[uuid.UUID | None] = fk("calls.id")
    text: Mapped[str] = mapped_column(Text)
    exact_words: Mapped[str | None] = mapped_column(Text)
    context: Mapped[str | None] = mapped_column(Text)  # what was being discussed
    category: Mapped[str] = mapped_column(String(32), default="other")
    status: Mapped[str] = mapped_column(String(12), default="open")  # open answered resolved
    evidence: Mapped[list[Any]] = jlist()  # what was used to answer it
    needs_human: Mapped[bool] = mapped_column(Boolean, default=False)
    recommended_response: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(16), default="tool")  # tool transcript staff
    resolved_by: Mapped[uuid.UUID | None] = fk("team_members.id")
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_col()


class CallIntelligence(Tenant, Base):
    """The structured record of one call. Each section says where its facts came from."""

    __tablename__ = "call_intelligence"
    call_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("calls.id", ondelete="CASCADE"), primary_key=True
    )
    lead_id: Mapped[uuid.UUID | None] = fk("leads.id")
    version: Mapped[str] = mapped_column(String(24))
    data: Mapped[dict[str, Any]] = jdict()
    unsupported_claims: Mapped[int] = mapped_column(Integer, default=0)
    llm_status: Mapped[str] = mapped_column(String(24), default="not_used")
    llm_request_id: Mapped[uuid.UUID | None] = fk("llm_requests.id")
    built_at: Mapped[datetime] = created_col()


class RecommendedAction(Tenant, Base):
    __tablename__ = "recommended_actions"
    __table_args__ = (UniqueConstraint("workspace_id", "lead_id", "dedupe_key"),)
    id: Mapped[uuid.UUID] = pk()
    lead_id: Mapped[uuid.UUID] = fk("leads.id", nullable=False, ondelete="CASCADE")
    call_id: Mapped[uuid.UUID | None] = fk("calls.id")
    dedupe_key: Mapped[str] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(String(300))
    reason: Mapped[str] = mapped_column(Text)
    evidence: Mapped[list[Any]] = jlist()
    priority: Mapped[int] = mapped_column(Integer, default=50)  # higher first
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(12), default="open", index=True)
    edited_from: Mapped[str | None] = mapped_column(String(300))
    dismiss_reason: Mapped[str | None] = mapped_column(String(300))
    task_id: Mapped[uuid.UUID | None] = fk("follow_ups.id")
    decided_by: Mapped[uuid.UUID | None] = fk("team_members.id")
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_col()


# ---------------------------------------------------------------- follow-up messages


class MessageTemplate(Tenant, Base):
    """An approved message. WhatsApp templates must also be approved by Meta."""

    __tablename__ = "message_templates"
    __table_args__ = (UniqueConstraint("workspace_id", "channel", "name", "language"),)
    id: Mapped[uuid.UUID] = pk()
    channel: Mapped[str] = mapped_column(String(12))  # email whatsapp sms
    name: Mapped[str] = mapped_column(String(80))
    language: Mapped[str] = mapped_column(String(12), default="en")
    subject: Mapped[str | None] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)  # {{name}} {{company}} {{agent}} {{property}}
    variables: Mapped[list[str]] = jlist()
    approved: Mapped[bool] = mapped_column(Boolean, default=False)
    approved_by: Mapped[uuid.UUID | None] = fk("team_members.id")
    created_at: Mapped[datetime] = created_col()


class OutboundMessage(Tenant, Base):
    """One scheduled follow-up message with its own retry limit."""

    __tablename__ = "outbound_messages"
    __table_args__ = (UniqueConstraint("workspace_id", "dedupe_key"),)
    id: Mapped[uuid.UUID] = pk()
    lead_id: Mapped[uuid.UUID] = fk("leads.id", nullable=False, ondelete="CASCADE")
    follow_up_id: Mapped[uuid.UUID | None] = fk("follow_ups.id")
    template_id: Mapped[uuid.UUID | None] = fk("message_templates.id")
    channel: Mapped[str] = mapped_column(String(12))
    dedupe_key: Mapped[str] = mapped_column(String(120))
    # scheduled sending sent delivered replied failed blocked cancelled
    status: Mapped[str] = mapped_column(String(12), default="scheduled", index=True)
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    provider_message_id: Mapped[str | None] = mapped_column(String(200), index=True)
    error: Mapped[str | None] = mapped_column(String(400))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    replied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    no_reply_task_id: Mapped[uuid.UUID | None] = mapped_column(ID)
    created_by: Mapped[str] = mapped_column(String(80), default="ai")
    created_at: Mapped[datetime] = created_col()
