"""Every service a workspace can connect: what it is for, what to enter, and a real test.

A test makes one harmless, read-only request to the provider and reports one of eight states.
"connected" means the details were accepted; "healthy" means the service itself answered."""

from __future__ import annotations

import asyncio
import re
import smtplib
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app import workspace
from app.providers.http import Outcome, UrlError, check_url, outcome_of, unreachable
from app.settings import get_settings

transport: httpx.AsyncBaseTransport | None = None  # tests put fake providers here


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    secret: bool = False
    required: bool = True
    help: str = ""
    placeholder: str = ""
    advanced: bool = False
    pattern: str = ""
    options: tuple[str, ...] = ()


Test = Callable[[AsyncSession, dict[str, Any]], Awaitable[Outcome]]


@dataclass(frozen=True)
class Service:
    key: str
    name: str
    group: str
    purpose: str
    fields: tuple[Field, ...]
    test: Test
    docs: str = ""
    required: bool = False
    markets: tuple[str, ...] = ()
    help: tuple[str, ...] = field(default_factory=tuple)  # troubleshooting
    managed: str = ""  # set up on the server, not in the dashboard


async def _request(method: str, url: str, **kw: Any) -> httpx.Response:
    async with httpx.AsyncClient(timeout=12, transport=transport) as http:
        return await http.request(method, url, **kw)


async def _get(url: str, ok: str = "Connected", **kw: Any) -> Outcome:
    began = time.monotonic()
    try:
        r = await _request("GET", url, **kw)
    except httpx.HTTPError as exc:
        return unreachable(exc)
    return outcome_of(r, ok, int((time.monotonic() - began) * 1000))


# ---------------------------------------------------------------- voice


async def test_dograh(db: AsyncSession, c: dict[str, Any]) -> Outcome:
    from app.dograh import provision
    from app.dograh.client import Dograh, DograhError

    api = Dograh(c["base_url"], c["api_key"], transport)
    t = time.monotonic()
    try:
        await api.health()
        await api.workflows()
        ms = int((time.monotonic() - t) * 1000)
        if not c.get("workflow_id"):
            return Outcome("connected", "Dograh answers. Next: set up the agent", ms)
        report = await provision.verify(db, api)
    except provision.ProvisionError as exc:
        return Outcome("configuration_required", str(exc))
    except DograhError as exc:
        if exc.status in (401, 403):
            return Outcome("authentication_failed", "Dograh refused the API key")
        if exc.status is None and not exc.retry:
            return Outcome("configuration_required", str(exc))
        if exc.status == 404:
            return Outcome("configuration_required", "The agent no longer exists in Dograh")
        return Outcome("temporarily_unavailable", str(exc))
    if report["ok"]:
        return Outcome("healthy", "The agent is published and up to date", ms, report)
    bad = "; ".join(f"{x['name']}: {x['detail']}" for x in report["checks"] if not x["ok"])
    return Outcome("degraded", bad[:400], ms, report)


async def test_deepgram(_db: AsyncSession, c: dict[str, Any]) -> Outcome:
    return await _get(
        "https://api.deepgram.com/v1/projects",
        "Key accepted by Deepgram",
        headers={"Authorization": f"Token {c['api_key']}"},
    )


async def test_rumik(_db: AsyncSession, c: dict[str, Any]) -> Outcome:
    """Rumik has no free endpoint to check a key, so this speaks one short word."""
    from app.voice.tts_bridge import RUMIK_URL, rumik_body

    try:
        r = await _request(
            "POST",
            RUMIK_URL,
            json=rumik_body("Hello.", "estara", c),
            headers={"Authorization": f"Bearer {c['api_key']}"},
        )
    except httpx.HTTPError as exc:
        return unreachable(exc)
    out = outcome_of(r, "Mulberry spoke a test word (24 kHz mono PCM)")
    if out.ok and (not r.content or len(r.content) % 2):
        return Outcome("degraded", "Rumik answered without usable audio", out.latency_ms)
    return out


# ---------------------------------------------------------------- telephony


async def test_twilio(_db: AsyncSession, c: dict[str, Any]) -> Outcome:
    base = f"https://api.twilio.com/2010-04-01/Accounts/{c['account_sid']}"
    out = await _get(
        f"{base}.json", "Twilio account active", auth=(c["account_sid"], c["auth_token"])
    )
    if not out.ok or not c.get("phone_number"):
        return out
    try:
        r = await _request(
            "GET",
            f"{base}/IncomingPhoneNumbers.json",
            params={"PhoneNumber": c["phone_number"]},
            auth=(c["account_sid"], c["auth_token"]),
        )
    except httpx.HTTPError as exc:
        return unreachable(exc)
    if r.status_code == 200 and not r.json().get("incoming_phone_numbers"):
        return Outcome("configuration_required", "That number is not on this Twilio account")
    return out


async def test_telnyx(_db: AsyncSession, c: dict[str, Any]) -> Outcome:
    return await _get(
        "https://api.telnyx.com/v2/phone_numbers",
        "Telnyx key accepted",
        params={"page[size]": 1},
        headers={"Authorization": f"Bearer {c['api_key']}"},
    )


async def test_vobiz(_db: AsyncSession, c: dict[str, Any]) -> Outcome:
    return await _get(
        f"https://api.vobiz.ai/api/v1/Account/{c['auth_id']}/",
        "Vobiz account active",
        headers={"X-Auth-ID": c["auth_id"], "X-Auth-Token": c["auth_token"]},
    )


async def test_other_carrier(_db: AsyncSession, c: dict[str, Any]) -> Outcome:
    return Outcome(
        "connected",
        "Saved. ESTARA cannot test this carrier: prove it with a real call through Dograh",
    )


# ---------------------------------------------------------------- platform


async def test_supabase(db: AsyncSession, _c: dict[str, Any]) -> Outcome:
    from app import dbguard
    from app.recordings import storage

    s, t = get_settings(), time.monotonic()
    try:
        issues = await dbguard.problems(db)
    except Exception as exc:
        return Outcome("temporarily_unavailable", f"Database error ({type(exc).__name__})")
    ms = int((time.monotonic() - t) * 1000)
    if s.auth_mode == "supabase":
        try:
            r = await _request(
                "GET", f"{s.supabase_url}/auth/v1/settings", headers={"apikey": s.supabase_anon_key}
            )
            if r.status_code != 200:
                return outcome_of(r)
            if not r.json().get("disable_signup"):
                issues.append("Supabase Auth still allows public sign-ups: turn them off")
        except httpx.HTTPError as exc:
            return unreachable(exc)
    if s.storage_backend == "supabase":
        try:
            private = await storage.bucket_is_private()
        except (storage.StorageError, httpx.HTTPError) as exc:
            return Outcome("configuration_required", str(exc))
        if private is None:
            issues.append(f"The storage bucket {s.storage_bucket} was not found")
        elif not private:
            issues.append(f"The storage bucket {s.storage_bucket} is public: make it private")
    if issues:
        return Outcome("degraded", "; ".join(issues), ms)
    return Outcome("healthy", "Database, access rules and storage are in order", ms)


async def test_cloudflare(_db: AsyncSession, _c: dict[str, Any]) -> Outcome:
    """Is this server reachable at its public address, and is Cloudflare in front of it?"""
    url = get_settings().public_base_url
    if not url:
        return Outcome(
            "configuration_required",
            "PUBLIC_BASE_URL is not set. Start a tunnel and enter its https address on the server",
        )
    try:
        r = await _request("GET", f"{url}/api/health/live")
    except httpx.HTTPError as exc:
        return unreachable(exc)
    out = outcome_of(r, "Reachable from the internet")
    if out.ok and r.headers.get("server", "").lower() != "cloudflare":
        return Outcome("connected", "Reachable, but not through Cloudflare", out.latency_ms)
    return out


# ---------------------------------------------------------------- messages


async def test_email(_db: AsyncSession, c: dict[str, Any]) -> Outcome:
    from app.providers.messaging import smtp_connect

    t = time.monotonic()

    def go() -> None:
        with smtp_connect(c) as s:
            s.noop()

    try:
        await asyncio.to_thread(go)
    except smtplib.SMTPAuthenticationError:
        return Outcome("authentication_failed", "The mail server refused the user name or password")
    except (smtplib.SMTPException, OSError) as exc:
        return Outcome("temporarily_unavailable", f"Mail server problem ({type(exc).__name__})")
    ms = int((time.monotonic() - t) * 1000)
    return Outcome("healthy", "Signed in to the mail server (no message was sent)", ms)


async def test_whatsapp(_db: AsyncSession, c: dict[str, Any]) -> Outcome:
    return await _get(
        f"https://graph.facebook.com/{c.get('api_version') or 'v23.0'}/{c['phone_number_id']}",
        "WhatsApp number found",
        params={"fields": "display_phone_number,verified_name,quality_rating"},
        headers={"Authorization": f"Bearer {c['access_token']}"},
    )


KEY = Field("api_key", "API key", secret=True)
NUMBER = Field(
    "phone_number",
    "Phone number",
    required=False,
    help="With country code, for example +97140000000",
    pattern=r"^\+\d{8,15}$",
)
SERVICES: dict[str, Service] = {
    s.key: s
    for s in (
        Service(
            "dograh",
            "Dograh",
            "Voice",
            "Answers the phone: listening, speaking and turn-taking",
            (
                Field(
                    "base_url",
                    "Dograh address",
                    help="Where Dograh runs, for example http://localhost:8001",
                    placeholder="https://dograh.example.com",
                ),
                Field("api_key", "API key", secret=True, help="Dograh: Settings > API Keys"),
                Field(
                    "embed_url",
                    "Browser call address",
                    required=False,
                    advanced=True,
                    help="For calls from the browser as a backup. In Dograh: Settings > Add to "
                    "Website > Headless voice widget. Paste the address after js.src in the code",
                    pattern=r"^https?://\S+/embed/dograh-widget\.js\?\S*token=\S+$",
                ),
            ),
            test_dograh,
            "https://docs.dograh.com",
            required=True,
            help=(
                "Unreachable: check that Dograh is running and that this server can open its "
                "address.",
                "Points at a different address: your tunnel address changed. Update "
                "PUBLIC_BASE_URL, restart, then choose Set up the agent again.",
                "Refused the API key: make a new key in Dograh under Settings > API Keys.",
            ),
        ),
        Service(
            "deepgram",
            "Deepgram",
            "Voice",
            "Turns speech into text (Nova-3)",
            (
                KEY,
                Field(
                    "language",
                    "Language",
                    required=False,
                    advanced=True,
                    help="multi understands several languages in one call",
                    options=("multi", "en", "hi", "ar"),
                ),
            ),
            test_deepgram,
            "https://console.deepgram.com",
            required=True,
            help=("Refused: the key was deleted, or belongs to another project.",),
        ),
        Service(
            "rumik",
            "Rumik Silk Mulberry",
            "Voice",
            "The agent's voice",
            (
                KEY,
                Field(
                    "speaker",
                    "Voice",
                    required=False,
                    help="A Rumik speaker name",
                    options=(
                        *("emma", "mia", "sophia", "ava", "ira", "siya", "aisha", "zoya"),
                        *("lucas", "noah", "theo", "adam"),
                    ),
                ),
                Field(
                    "voice_description",
                    "How the voice should sound",
                    required=False,
                    advanced=True,
                    help="Plain words, for example: a calm, warm male consultant in his forties",
                ),
            ),
            test_rumik,
            "https://playground.rumik.ai",
            required=True,
            help=("Testing speaks one short word, which Rumik may charge for.",),
        ),
        Service(
            "twilio",
            "Twilio",
            "Telephone",
            "Phone number, and SMS in the US and Australia",
            (
                Field("account_sid", "Account SID", pattern=r"^AC[0-9a-fA-F]{32}$"),
                Field("auth_token", "Auth token", secret=True),
                NUMBER,
                Field(
                    "sms_from",
                    "SMS sender number",
                    required=False,
                    advanced=True,
                    pattern=r"^\+\d{8,15}$",
                ),
            ),
            test_twilio,
            "https://console.twilio.com",
            markets=("AE", "US", "GB", "AU"),
            help=("Also add the same number in Dograh under Telephony and choose the agent.",),
        ),
        Service(
            "telnyx",
            "Telnyx",
            "Telephone",
            "Phone number",
            (KEY, NUMBER),
            test_telnyx,
            "https://portal.telnyx.com",
            markets=("AE", "US", "GB", "AU"),
            help=("Also add the same number in Dograh under Telephony and choose the agent.",),
        ),
        Service(
            "vobiz",
            "Vobiz",
            "Telephone",
            "Phone number in India",
            (Field("auth_id", "Auth ID"), Field("auth_token", "Auth token", secret=True), NUMBER),
            test_vobiz,
            "https://vobiz.ai",
            markets=("IN",),
            help=("Also add the same number in Dograh under Telephony and choose the agent.",),
        ),
        Service(
            "other_carrier",
            "Another carrier",
            "Telephone",
            "A local provider set up in Dograh (for example over SIP)",
            (Field("carrier", "Carrier name"), NUMBER),
            test_other_carrier,
        ),
        Service(
            "supabase",
            "Supabase",
            "Platform",
            "Database, sign-in and private storage",
            (),
            test_supabase,
            "https://supabase.com/dashboard",
            required=True,
            managed="Set on the server by your administrator (see the setup guide).",
            help=("Public sign-ups: Supabase > Authentication > Sign In / Providers.",),
        ),
        Service(
            "cloudflare",
            "Public address",
            "Platform",
            "The https address that Dograh and message providers use to reach ESTARA",
            (),
            test_cloudflare,
            "https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/",
            required=True,
            managed="A Cloudflare Tunnel or ngrok during a demo; your own domain after that.",
            help=("Unreachable: the tunnel stopped, or its address changed.",),
        ),
        Service(
            "email",
            "Email",
            "Messages",
            "Follow-up emails, from your own mail account",
            (
                Field("host", "Mail server (SMTP)", placeholder="smtp.example.com"),
                Field("port", "Port", required=False, advanced=True, help="587, or 465 for SSL"),
                Field("username", "User name", required=False),
                Field("password", "Password", secret=True, required=False),
                Field(
                    "from_address",
                    "Send from",
                    pattern=r"^[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+$",
                    placeholder="sales@example.com",
                ),
                Field(
                    "reply_to",
                    "Replies go to",
                    required=False,
                    advanced=True,
                    pattern=r"^[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+$",
                ),
            ),
            test_email,
            help=("Many mail services need an app password instead of your usual one.",),
        ),
        Service(
            "whatsapp",
            "WhatsApp Business",
            "Messages",
            "Follow-ups with templates Meta has approved",
            (
                Field("phone_number_id", "Phone number ID", pattern=r"^\d{6,24}$"),
                Field("access_token", "Access token", secret=True),
                Field(
                    "app_secret",
                    "App secret",
                    secret=True,
                    help="Proves that replies and delivery reports really come from Meta",
                ),
                Field(
                    "api_version",
                    "Graph API version",
                    required=False,
                    advanced=True,
                    pattern=r"^v\d{1,2}\.\d$",
                    placeholder="v23.0",
                ),
            ),
            test_whatsapp,
            "https://business.facebook.com",
            help=("Use a permanent system-user token: temporary tokens stop after a day.",),
        ),
    )
}


class ConfigError(ValueError):
    pass


async def clean(service: Service, given: dict[str, Any], saved: set[str]) -> tuple[dict, dict]:
    """Validate what was typed. Returns (plain settings, secrets). A blank secret keeps the
    saved one."""
    known = {f.key: f for f in service.fields}
    if unknown := set(given) - known.keys():
        raise ConfigError(f"Unknown setting: {', '.join(sorted(unknown))}")
    config: dict[str, Any] = {}
    secrets: dict[str, str] = {}
    for f in service.fields:
        v = str(given.get(f.key) or "").strip()
        if not v:
            if f.required and f.key not in saved:
                raise ConfigError(f"{f.label} is missing")
            if f.key in given and not f.secret:
                config[f.key] = ""
            continue
        if len(v) > 2000 or "\n" in v or "\r" in v:
            raise ConfigError(f"{f.label} does not look right")
        if f.pattern and not re.match(f.pattern, v):
            raise ConfigError(f"{f.label} does not look right" + (f". {f.help}" if f.help else ""))
        if f.options and v not in f.options:
            raise ConfigError(f"{f.label}: choose one of the options")
        if f.key in ("base_url", "host"):
            try:
                checked = await check_url(v if f.key == "base_url" else f"https://{v}")
                v = checked if f.key == "base_url" else v
            except UrlError as exc:
                raise ConfigError(f"{f.label}: {exc}") from None
        if f.secret:
            secrets[f.key] = v
        else:
            config[f.key] = v
    return config, secrets


def for_market(service: Service) -> bool:
    return not service.markets or workspace.profile().market in service.markets
