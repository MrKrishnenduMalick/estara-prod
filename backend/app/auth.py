"""Sign-in, sessions and permissions.

AUTH_MODE=supabase: the browser signs in with Supabase Auth (password, then an MFA code). It
hands the Supabase access token to /api/auth/exchange, which verifies the signature, audience,
expiry and assurance level (aal2 when MFA is required), finds the staff member, and returns an
ESTARA session. AUTH_MODE=local: password plus TOTP, checked here, for a demo laptop.

An ESTARA session is a short-lived signed token naming the member, workspace, session version
and whether MFA was passed. It is sent in the Authorization header (no cookies, so no CSRF).
Changing the session version (sign out everywhere, role change, deactivation) ends it."""

from __future__ import annotations

import asyncio
import ipaddress
import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

import httpx
import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app import mfa, secretbox, workspace
from app.audit import record
from app.db import get_db
from app.models import Role, TeamMember, Workspace
from app.settings import get_settings

_hasher = PasswordHasher()
_DUMMY = _hasher.hash("timing-equaliser")
ALGORITHM = "HS256"
CHALLENGE_MINUTES = 5


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(hashed: str | None, password: str) -> bool:
    try:
        return _hasher.verify(hashed or _DUMMY, password) and bool(hashed)
    except (VerificationError, InvalidHashError):
        return False


def _sign(claims: dict[str, Any], life: timedelta) -> tuple[str, datetime]:
    expires = datetime.now(UTC) + life
    key = get_settings().session_secret.get_secret_value()
    return jwt.encode(claims | {"exp": expires, "iss": "estara"}, key, ALGORITHM), expires


def _read(token: str, use: str) -> dict[str, Any]:
    claims = jwt.decode(
        token,
        get_settings().session_secret.get_secret_value(),
        algorithms=[ALGORITHM],
        issuer="estara",
        options={"require": ["exp", "sub", "ws", "use"]},
    )
    if claims["use"] != use:
        raise jwt.InvalidTokenError("wrong token use")
    return claims


def issue_token(member: TeamMember, *, mfa_passed: bool) -> tuple[str, datetime]:
    return _sign(
        {
            "use": "session",
            "sub": str(member.id),
            "ws": str(member.workspace_id),
            "ver": member.session_version,
            "mfa": mfa_passed,
        },
        timedelta(hours=get_settings().token_hours),
    )


@dataclass
class CurrentUser:
    member: TeamMember
    permissions: set[str]
    mfa_passed: bool = False
    # MFA is required for this role but not set up yet: only the set-up screens answer.
    must_enrol: bool = False

    @property
    def label(self) -> str:
        return f"{self.member.full_name} <{self.member.email}>"

    def can(self, permission: str) -> bool:
        return permission in self.permissions


def mfa_needed(member: TeamMember) -> bool:
    """Demo accounts are shared and hold fictional data only, so they skip MFA."""
    return member.role in get_settings().mfa_roles and not (
        member.is_demo and workspace.profile().is_demo
    )


async def session_user(
    request: Request, db: Annotated[AsyncSession, Depends(get_db)]
) -> CurrentUser:
    """The signed-in member, even when MFA still has to be set up."""
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in required")
    expired = HTTPException(status.HTTP_401_UNAUTHORIZED, "Session expired, sign in again")
    try:
        claims = _read(header[7:], "session")
        member_id, ws = uuid.UUID(claims["sub"]), uuid.UUID(claims["ws"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise expired from None
    try:
        await workspace.use(db, ws, user_id=member_id)
    except LookupError:
        raise expired from None
    current = await db.get(Workspace, ws)
    member = await db.get(TeamMember, member_id)
    if member is None or not member.active or current is None or current.status != "active":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Account not active")
    if claims.get("ver") != member.session_version:
        raise expired
    role = await db.get(Role, member.role)
    passed = bool(claims.get("mfa"))
    return CurrentUser(
        member,
        set(role.permissions if role else []),
        mfa_passed=passed,
        must_enrol=mfa_needed(member) and not passed,
    )


async def current_user(user: Annotated[CurrentUser, Depends(session_user)]) -> CurrentUser:
    if user.must_enrol:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            {"code": "mfa_required", "message": "Set up two-step sign-in to continue"},
        )
    return user


def require(permission: str):  # noqa: ANN201
    async def check(user: Annotated[CurrentUser, Depends(current_user)]) -> CurrentUser:
        if not user.can(permission):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Your role cannot do this")
        return user

    check.permission = permission  # type: ignore[attr-defined]  # read by the route-guard test
    return check


# ---------------------------------------------------------------- rate limit (memory)

_attempts: dict[str, deque[float]] = defaultdict(deque)
MAX_ATTEMPTS, WINDOW = 10, 600


def _allowed(key: str, limit: int = MAX_ATTEMPTS) -> bool:
    q, t = _attempts[key], time.monotonic()
    while q and t - q[0] > WINDOW:
        q.popleft()
    if len(q) >= limit:
        return False
    q.append(t)
    if len(_attempts) > 20000:
        for k in [k for k, v in _attempts.items() if not v or t - v[-1] > WINDOW]:
            _attempts.pop(k, None)
    return True


def client_ip(request: Request) -> str:
    """The caller's address. Forwarding headers are believed only behind a trusted proxy:
    otherwise anyone could pick a new address per request and dodge the limits."""
    if get_settings().trust_proxy_headers:
        for name in ("cf-connecting-ip", "x-forwarded-for"):
            raw = request.headers.get(name, "").split(",")[0].strip()
            try:
                return str(ipaddress.ip_address(raw))
            except ValueError:
                continue
    return request.client.host if request.client else "unknown"


def _too_many() -> HTTPException:
    return HTTPException(
        status.HTTP_429_TOO_MANY_REQUESTS,
        "Too many sign-in attempts. Wait ten minutes and try again.",
    )


# ---------------------------------------------------------------- routes

router = APIRouter(prefix="/api/auth", tags=["auth"])
Db = Annotated[AsyncSession, Depends(get_db)]


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)
    workspace: str | None = Field(None, max_length=48)


async def _finish(
    db: AsyncSession, member: TeamMember, request: Request, *, mfa_passed: bool
) -> dict[str, Any]:
    member.last_login_at = datetime.now(UTC)
    await record(db, member, "auth.login", ip=client_ip(request), detail={"two_step": mfa_passed})
    await db.commit()
    token, expires = issue_token(member, mfa_passed=mfa_passed)
    role = await db.get(Role, member.role)
    return {
        "token": token,
        "expires_at": expires.isoformat(),
        "user": me_out(member, role),
        "setup_two_step": mfa_needed(member) and not mfa_passed,
    }


@router.get("/config")
async def auth_config() -> dict[str, Any]:
    s = get_settings()
    return {
        "mode": s.auth_mode,
        "supabase_url": s.supabase_url if s.auth_mode == "supabase" else None,
        "supabase_anon_key": s.supabase_anon_key if s.auth_mode == "supabase" else None,
    }


@router.post("/login")
async def login(body: LoginIn, request: Request, db: Db) -> dict:
    if get_settings().auth_mode != "local":
        raise HTTPException(409, "This server signs in with Supabase Auth")
    if not _allowed(f"ip:{client_ip(request)}", 30) or not _allowed(f"email:{body.email.lower()}"):
        raise _too_many()
    wrong = HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong email or password")
    found = await workspace.memberships(db, body.email)
    if body.workspace:
        found = [m for m in found if m["slug"] == body.workspace]
    matched: list[tuple[dict[str, Any], TeamMember]] = []
    for m in found[:10]:
        await workspace.use(db, m["workspace_id"], user_id=m["member_id"])
        member = await db.get(TeamMember, m["member_id"])
        if member and await asyncio.to_thread(verify_password, member.password_hash, body.password):
            matched.append((m, member))
        db.expunge_all()
    if not found:
        await asyncio.to_thread(verify_password, None, body.password)
    if not matched:
        raise wrong
    if len(matched) > 1:
        return {"choose_workspace": [{"slug": m["slug"], "name": m["name"]} for m, _ in matched]}
    m = matched[0][0]
    await workspace.use(db, m["workspace_id"], user_id=m["member_id"])
    member = await db.get(TeamMember, m["member_id"])
    if member.mfa_enabled:
        challenge, _ = _sign(
            {"use": "mfa", "sub": str(member.id), "ws": str(member.workspace_id)},
            timedelta(minutes=CHALLENGE_MINUTES),
        )
        return {"two_step_required": True, "challenge": challenge}
    return await _finish(db, member, request, mfa_passed=False)


class CodeIn(BaseModel):
    challenge: str = Field(max_length=2000)
    code: str = Field(min_length=6, max_length=10)


@router.post("/login/code")
async def login_code(body: CodeIn, request: Request, db: Db) -> dict:
    try:
        claims = _read(body.challenge, "mfa")
    except jwt.PyJWTError:
        raise HTTPException(401, "That took too long. Sign in again") from None
    if not _allowed(f"code:{claims['sub']}", 6):
        raise _too_many()
    await workspace.use(db, uuid.UUID(claims["ws"]), user_id=uuid.UUID(claims["sub"]))
    member = await db.get(TeamMember, uuid.UUID(claims["sub"]), with_for_update=True)
    if member is None or not member.active or not _check_code(member, body.code):
        raise HTTPException(401, "That code is not right. Try the newest one")
    return await _finish(db, member, request, mfa_passed=True)


def _check_code(member: TeamMember, code: str) -> bool:
    if not member.mfa_secret_enc:
        return False
    secret = secretbox.open_(member.mfa_secret_enc, member.workspace_id, f"mfa:{member.id}")
    step = mfa.verify(secret, code, member.mfa_last_step)
    if step is None:
        return False
    member.mfa_last_step = step
    return True


@router.post("/mfa/setup")
async def mfa_setup(db: Db, user: Annotated[CurrentUser, Depends(session_user)]) -> dict:
    if get_settings().auth_mode != "local":
        raise HTTPException(409, "Two-step sign-in is managed by Supabase Auth")
    if user.member.mfa_enabled:
        raise HTTPException(409, "Two-step sign-in is already on")
    if user.member.is_demo:
        raise HTTPException(409, "Shared demo accounts cannot use two-step sign-in")
    secret = mfa.new_secret()
    user.member.mfa_secret_enc = secretbox.seal(
        secret, user.member.workspace_id, f"mfa:{user.member.id}"
    )
    await db.commit()
    return {"secret": secret, "uri": mfa.uri(secret, user.member.email)}


class EnableIn(BaseModel):
    code: str = Field(min_length=6, max_length=10)


@router.post("/mfa/enable")
async def mfa_enable(
    body: EnableIn, request: Request, db: Db, user: Annotated[CurrentUser, Depends(session_user)]
) -> dict:
    if user.member.mfa_enabled:
        raise HTTPException(409, "Two-step sign-in is already on")
    if not _allowed(f"code:{user.member.id}", 6):
        raise _too_many()
    if not _check_code(user.member, body.code):
        raise HTTPException(422, "That code is not right. Try the newest one")
    user.member.mfa_enabled = True
    user.member.session_version += 1
    await record(db, user.member, "auth.two_step_on", ip=client_ip(request))
    return await _finish(db, user.member, request, mfa_passed=True)


# ---------------------------------------------------------------- Supabase Auth

_jwks: dict[str, jwt.PyJWKClient] = {}


def _supabase_claims(token: str) -> dict[str, Any]:
    s = get_settings()
    issuer = f"{s.supabase_url}/auth/v1"
    alg = jwt.get_unverified_header(token).get("alg")
    if alg == "HS256" and s.supabase_jwt_secret:  # projects still on the legacy shared secret
        key: Any = s.supabase_jwt_secret.get_secret_value()
        algorithms = ["HS256"]
    elif alg not in ("ES256", "RS256"):
        raise jwt.InvalidAlgorithmError("unexpected signing method")
    else:
        client = _jwks.setdefault(
            issuer, jwt.PyJWKClient(f"{issuer}/.well-known/jwks.json", cache_keys=True, timeout=8)
        )
        key, algorithms = client.get_signing_key_from_jwt(token).key, ["ES256", "RS256"]
    return jwt.decode(
        token,
        key,
        algorithms=algorithms,
        audience="authenticated",
        issuer=issuer,
        options={"require": ["exp", "sub", "aud", "iss"]},
    )


async def _linking_is_safe() -> None:
    """A staff seat is claimed by email on first sign-in. If the Supabase project lets anyone
    register without confirming the address, a stranger could claim someone's seat, so that
    combination is refused."""
    s = get_settings()
    try:
        async with httpx.AsyncClient(timeout=8) as http:
            r = await http.get(
                f"{s.supabase_url}/auth/v1/settings", headers={"apikey": s.supabase_anon_key}
            )
        r.raise_for_status()
        conf = r.json()
    except (httpx.HTTPError, ValueError):
        raise HTTPException(503, "Supabase could not be reached. Try again shortly") from None
    if not conf.get("disable_signup") and conf.get("mailer_autoconfirm"):
        raise HTTPException(
            403,
            "Supabase allows public sign-up without email confirmation. An administrator must "
            "turn off public sign-ups (or require confirmation) before staff can be linked",
        )


class ExchangeIn(BaseModel):
    access_token: str = Field(max_length=8000)
    workspace: str | None = Field(None, max_length=48)


@router.post("/exchange")
async def exchange(body: ExchangeIn, request: Request, db: Db) -> dict:
    if get_settings().auth_mode != "supabase":
        raise HTTPException(409, "This server does not use Supabase Auth")
    if not _allowed(f"ip:{client_ip(request)}", 60):
        raise _too_many()
    try:
        claims = await asyncio.to_thread(_supabase_claims, body.access_token)
        auth_id = uuid.UUID(claims["sub"])
    except (jwt.PyJWTError, ValueError):
        raise HTTPException(401, "Supabase sign-in could not be verified") from None
    email = str(claims.get("email") or "")
    found = await workspace.memberships(db, email)
    if body.workspace:
        found = [m for m in found if m["slug"] == body.workspace]
    if not found:
        raise HTTPException(403, "This account has no access to ESTARA. Ask your administrator")
    if len(found) > 1:
        return {"choose_workspace": [{"slug": m["slug"], "name": m["name"]} for m in found]}
    m = found[0]
    await workspace.use(db, m["workspace_id"], user_id=m["member_id"])
    member = await db.get(TeamMember, m["member_id"])
    if member.auth_user_id is None:
        await _linking_is_safe()
        member.auth_user_id = auth_id
    elif member.auth_user_id != auth_id:
        raise HTTPException(403, "This email belongs to a different Supabase user")
    passed = claims.get("aal") == "aal2"
    if mfa_needed(member) and not passed:
        await db.commit()
        return {"supabase_two_step_required": True}
    return await _finish(db, member, request, mfa_passed=passed)


# ---------------------------------------------------------------- session


def me_out(member: TeamMember, role: Role | None) -> dict:
    p = workspace.profile()
    return {
        "id": str(member.id),
        "email": member.email,
        "full_name": member.full_name,
        "role": member.role,
        "role_label": role.label if role else member.role,
        "permissions": sorted(role.permissions) if role else [],
        "is_demo": member.is_demo,
        "two_step": member.mfa_enabled,
        "workspace": {
            "slug": p.slug,
            "company": p.company_name,
            "agent": p.agent_name,
            "market": p.market,
            "is_demo": p.is_demo,
        },
    }


@router.get("/me")
async def me(user: Annotated[CurrentUser, Depends(session_user)], db: Db) -> dict:
    return me_out(user.member, await db.get(Role, user.member.role)) | {
        "setup_two_step": user.must_enrol
    }


@router.post("/sign-out-everywhere")
async def sign_out_everywhere(
    request: Request, db: Db, user: Annotated[CurrentUser, Depends(session_user)]
) -> dict:
    user.member.session_version += 1
    await record(db, user.member, "auth.sign_out_everywhere", ip=client_ip(request))
    await db.commit()
    return {"ok": True}
