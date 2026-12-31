"""The locked Dograh -> ESTARA contract: eight tools, each with one strict input model.

The same models validate every request and generate the tool definitions that provisioning
sends to Dograh, so the two cannot drift. Fields Dograh fills itself (the run id) are added
by Dograh as preset parameters; the model never chooses them."""

from __future__ import annotations

import typing
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from app import vocab


def _blank(v: Any) -> Any:
    """Voice models often send "" or "null" for something they don't know."""
    return None if isinstance(v, str) and v.strip().lower() in ("", "null", "none", "n/a") else v


def _names(v: Any) -> Any:
    if isinstance(v, str):
        return [x.strip() for x in v.split(",") if x.strip()]
    return v


Text = Annotated[str | None, BeforeValidator(_blank)]
Num = Annotated[float | None, BeforeValidator(_blank)]
Whole = Annotated[int | None, BeforeValidator(_blank)]
Flag = Annotated[bool | None, BeforeValidator(_blank)]
Names = Annotated[list[str] | None, BeforeValidator(_names), BeforeValidator(_blank)]


class ToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, str_max_length=2000)


class ProjectInfo(ToolInput):
    project_id: str = Field(
        min_length=1,
        max_length=200,
        description="The project_id or unit_id from an earlier result, or the project's name",
    )
    question: Text = Field(
        None,
        max_length=500,
        description="The caller's exact question about the project, company, process or payment "
        "terms, if they asked one",
    )


class Requirements(ToolInput):
    city: Text = Field(None, max_length=80, description="City, e.g. Dubai")
    locality: Text = Field(None, max_length=120, description="Area, e.g. Dubai Marina")
    property_type: Text = Field(
        None, max_length=40, description="One of: " + ", ".join(sorted(vocab.PROPERTY_TYPES))
    )
    bedrooms: Whole = Field(None, ge=0, le=20, description="Number of bedrooms; 0 for a studio")
    budget: Text = Field(
        None, max_length=80, description="Budget exactly as said, e.g. '2 million dirhams'"
    )
    budget_type: Text = Field(
        None,
        max_length=20,
        description="maximum if they said it is a limit, flexible if they can stretch, "
        "otherwise preferred",
    )
    listing_type: Text = Field(None, max_length=8, description="sale or rent")
    min_area: Num = Field(None, gt=0, le=1_000_000, description="Smallest size, square feet")
    possession_by: Text = Field(
        None, max_length=60, description="Needed by, e.g. 'June 2027', or 'ready to move'"
    )
    amenities: Names = Field(None, max_length=15, description="Must-have amenities")
    parking: Flag = Field(None, description="True if they need parking")
    workplace: Text = Field(
        None,
        max_length=160,
        description=(
            "A workplace or regular destination and any stated distance limit; "
            "save only if the buyer mentions it"
        ),
    )
    correction: Flag = Field(
        False,
        description=(
            "True only when the caller explicitly corrects or replaces an earlier "
            "requirement, not when adding another acceptable option"
        ),
    )

    @model_validator(mode="before")
    @classmethod
    def _flatten(cls, data: Any) -> Any:
        """Accept {"requirements": {...}} as well as the fields directly."""
        if isinstance(data, dict) and isinstance(data.get("requirements"), dict):
            rest = {k: v for k, v in data.items() if k != "requirements"}
            data = {**data["requirements"], **rest}
        return data


class SearchUnits(Requirements):
    pass


class VisitSlots(ToolInput):
    project_id: str = Field(
        min_length=1, max_length=200, description="The unit_id or project_id to visit"
    )
    window: Text = Field(
        None, max_length=80, description="When they would like to come, e.g. 'Saturday morning'"
    )


class LeadInput(Requirements):
    name: Text = Field(None, max_length=120, description="The caller's name")
    phone: Text = Field(
        None, max_length=32, description="Only if they give a different number to call back on"
    )
    email: Text = Field(None, max_length=254, description="Email, if offered")
    purpose: Text = Field(
        None, max_length=24, description="One of: " + ", ".join(sorted(vocab.PURPOSES))
    )
    timeline: Text = Field(None, max_length=120, description="When they want to buy, as said")
    financing: Text = Field(
        None, max_length=24, description="One of: " + ", ".join(sorted(vocab.FINANCING))
    )
    down_payment: Text = Field(None, max_length=80, description="Only if they volunteer it")
    decision_makers: Text = Field(None, max_length=200, description="Who else decides")
    family_size: Whole = Field(None, ge=1, le=40, description="People who will live there")
    floor_preference: Text = Field(None, max_length=80, description="e.g. 'high floor'")
    alternative_locations: Names = Field(None, max_length=8, description="Other areas they accept")
    previous_searches: Text = Field(None, max_length=300, description="What they have seen so far")
    competitor_projects: Text = Field(None, max_length=300, description="Other projects named")
    other_needs: Text = Field(None, max_length=500, description="Anything else that matters")
    visit_interest: Flag = Field(None, description="True if they want to visit")
    recording_consent: Flag = Field(
        None, description="The caller's answer when you asked permission to record"
    )
    inferred: Names = Field(
        None,
        max_length=20,
        description="Names of fields above that you are guessing, not that the caller stated",
    )


class VisitRequest(ToolInput):
    slot_id: str = Field(min_length=1, max_length=64, description="slot_id from get_visit_slots")
    unit_id: str = Field(min_length=1, max_length=200, description="The unit they want to see")
    lead_id: Text = Field(None, max_length=64, description="lead_id, if you have it")
    rep_id: Text = Field(None, max_length=64, description="Leave empty: ESTARA assigns the rep")
    name: Text = Field(None, max_length=120, description="The caller's name")
    phone: Text = Field(None, max_length=32, description="Number to reach them on")


class ConcernInput(ToolInput):
    text: str = Field(min_length=1, max_length=1000, description="The concern in one sentence")
    exact_words: str = Field(
        min_length=1, max_length=2000, description="What the caller said, word for word"
    )
    category: Text = Field(
        None, max_length=32, description="One of: " + ", ".join(sorted(vocab.OBJECTION_CATEGORIES))
    )
    unit_id: Text = Field(None, max_length=200, description="The unit it is about, if any")
    resolved: Flag = Field(None, description="True only if they said your answer settled it")
    needs_person: Flag = Field(None, description="True if a person should handle it")


class CallbackTask(ToolInput):
    reason: str = Field(min_length=1, max_length=500, description="Why they want a person")
    when: Text = Field(None, max_length=120, description="When suits them, as said")
    lead_id: Text = Field(None, max_length=64, description="lead_id, if you have it")
    phone: Text = Field(None, max_length=32, description="Number to call, if different")
    want_transfer: Flag = Field(None, description="True if they want to be connected right now")


class FollowUp(ToolInput):
    date: str = Field(
        min_length=1, max_length=120, description="When to follow up, as said: 'in two weeks'"
    )
    channel: Annotated[
        Literal["email", "whatsapp", "sms", "call"],
        BeforeValidator(lambda v: str(v).strip().lower() if v else "call"),
    ] = Field("call", description="email, whatsapp, sms or call: the one they agreed to")
    lead_id: Text = Field(None, max_length=64, description="lead_id, if you have it")
    agreed: Flag = Field(
        None, description="True only if they clearly agreed to be messaged on this channel"
    )
    exact_words: Text = Field(None, max_length=1000, description="What they said, word for word")


WRITES = {
    "create_or_update_lead",
    "request_site_visit",
    "log_concern",
    "create_callback_task",
    "schedule_followup",
}
TOOLS: dict[str, tuple[type[ToolInput], str, str | None]] = {
    "get_project_info": (
        ProjectInfo,
        "Verified facts about a project or unit: overview, amenities, possession and answers "
        "from approved documents. Use for every question about a project, the company, payment "
        "terms or process. If it returns not_confirmed, say the team will confirm.",
        "Let me check that for you.",
    ),
    "search_units": (
        SearchUnits,
        "Search live inventory. Returns only units that are available now and meet every "
        "requirement given, with prices ready to say. Call it whenever a requirement is given "
        "or changes. Never mention a unit or price that is not in the result.",
        "Let me see what we have.",
    ),
    "get_visit_slots": (
        VisitSlots,
        "Free site-visit times for a unit or project. Offer two or three of them.",
        "Let me look at the visit times.",
    ),
    "create_or_update_lead": (
        LeadInput,
        "Save what the caller told you about themselves and their needs. Call it as you learn "
        "things; send only what is new or changed. Put guesses in `inferred`.",
        None,
    ),
    "request_site_visit": (
        VisitRequest,
        "Ask for a site visit at a slot from get_visit_slots. This creates a request: the sales "
        "team confirms it. Never tell the caller a visit is confirmed.",
        "Let me put that request in.",
    ),
    "log_concern": (
        ConcernInput,
        "Record a worry, objection or hesitation in the caller's exact words. Returns verified "
        "points that may help and whether a person should take over.",
        None,
    ),
    "create_callback_task": (
        CallbackTask,
        "Use when the caller asks for a person, wants to negotiate, has a legal question or a "
        "complaint, or you cannot confirm something they need. Says whether a live transfer is "
        "possible.",
        None,
    ),
    "schedule_followup": (
        FollowUp,
        "Use when the caller wants to decide later: records the date and the channel they "
        "agreed to.",
        None,
    ),
}

_JSON = {str: "string", float: "number", int: "number", bool: "boolean", list: "array"}


def _kind(annotation: Any) -> str:
    for t in [annotation, *typing.get_args(annotation)]:
        base = typing.get_origin(t) or t
        if base is Literal:
            return "string"
        if base in _JSON:
            return _JSON[base]
        if base is Annotated:
            return _kind(typing.get_args(t)[0])
    for t in typing.get_args(annotation):
        found = _kind(t)
        if found:
            return found
    return "string"


def parameters(name: str) -> list[dict[str, Any]]:
    """The tool's parameters in Dograh's own format (api/schemas/tool.py, ToolParameter)."""
    model = TOOLS[name][0]
    return [
        {
            "name": f,
            "type": _kind(info.annotation),
            "description": info.description or f,
            "required": info.is_required(),
        }
        for f, info in model.model_fields.items()
    ]
