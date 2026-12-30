"""Environment settings: deployment-wide values and the few secrets that cannot live in the
database (database passwords, signing and encryption keys). Client credentials such as Groq,
Dograh or telephony keys are entered in the dashboard and stored encrypted per workspace."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_SECRET = "dev-only-secret-change-me-0123456789abcdef"  # noqa: S105


def _driver(v: str) -> str:
    v = v.strip().strip("'\"")
    if v.startswith("psql "):
        v = v[5:].strip().strip("'\"")
    for prefix in ("postgres://", "postgresql://"):
        if v.startswith(prefix):
            return "postgresql+psycopg://" + v[len(prefix) :]
    return v


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: Literal["development", "test", "production"] = "development"
    log_format: Literal["", "text", "json"] = ""  # empty: json in production, text otherwise

    # The API and worker connect as the restricted role estara_app (owns nothing, cannot
    # bypass Row Level Security). Migrations and provisioning use the owner's address.
    database_url: str = "postgresql+psycopg://estara_app:estara_app@localhost:5432/estara"
    migration_database_url: str = ""

    session_secret: SecretStr = SecretStr(DEV_SECRET)
    token_hours: int = Field(default=10, ge=1, le=24)
    cors_origins: str = "http://localhost:3080"
    public_base_url: str = ""  # this API's public https address (Dograh and providers call it)

    # Sign-in. supabase: Supabase Auth with its own MFA. local: built-in password + TOTP, for
    # a laptop demo without a Supabase project; refused in production unless allowed.
    auth_mode: Literal["supabase", "local"] = "local"
    allow_local_auth_in_production: bool = False
    supabase_url: str = ""
    supabase_anon_key: str = ""  # publishable key, used by the browser
    supabase_jwt_secret: SecretStr | None = None  # only for projects on legacy HS256 tokens
    supabase_service_key: SecretStr | None = None  # server only: private storage
    mfa_required_roles: str = "admin,manager"

    # Workspaces
    default_workspace: str = "demo"  # slug the public pages use when none is named
    default_market: str = "AE"
    demo_mode: bool = True  # fallback before a workspace is loaded; each workspace has its own
    company_name: str = "Estara Realty"
    agent_name: str = "Tara"
    seed_admin_email: str = "owner@estara-demo.com"
    seed_admin_password: SecretStr | None = None
    demo_password: SecretStr = SecretStr("EstaraDemo2026!")
    internal_secret: SecretStr | None = None  # scheduler endpoints
    dataset_dir: str = ""

    # Encrypts credentials saved from the dashboard. Required in production.
    secrets_encryption_key: SecretStr | None = None
    secrets_encryption_keys_old: SecretStr | None = None

    # Call policy (locked plan, section 7)
    max_call_seconds: int = Field(default=1800, ge=60, le=3600)
    handover_offer_seconds: int = Field(default=1740, ge=60, le=3600)
    voice_calls_per_day: int = 200
    voice_calls_per_ip_hour: int = 6
    tool_calls_per_minute: int = Field(default=60, ge=5, le=1000)
    tool_timeout_seconds: float = Field(default=4.5, gt=0, le=30)

    # Retention maximums (locked plan, section 9). A workspace may choose shorter, never longer.
    recording_retention_days: int = Field(default=90, ge=1, le=90)
    transcript_retention_days: int = Field(default=365, ge=1, le=366)
    audit_retention_days: int = Field(default=730, ge=730, le=3650)

    # Private storage for recordings: a folder outside the web root, or a private bucket.
    storage_backend: Literal["local", "supabase"] = "local"
    storage_dir: str = "./storage"
    storage_bucket: str = "estara-recordings"

    # Lets http and private addresses be used for Dograh on the same laptop or network.
    allow_private_provider_urls: bool = True
    notify_webhook_url: str = ""
    proximity_default_km: float = Field(default=5.0, gt=0, le=50)
    upload_max_mb: int = 10
    worker_interval_seconds: int = Field(default=30, ge=5, le=3600)
    trust_proxy_headers: bool = False  # true only behind Cloudflare or your own proxy

    @field_validator("database_url", "migration_database_url")
    @classmethod
    def _url(cls, v: str) -> str:
        return _driver(v) if v else v

    @field_validator("public_base_url", "supabase_url")
    @classmethod
    def _slash(cls, v: str) -> str:
        return v.strip().rstrip("/")

    @field_validator("session_secret")
    @classmethod
    def _secret(cls, v: SecretStr) -> SecretStr:
        if len(v.get_secret_value()) < 32:
            raise ValueError("SESSION_SECRET must be at least 32 characters")
        return v

    @property
    def owner_url(self) -> str:
        return self.migration_database_url or self.database_url

    @property
    def origins(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.cors_origins.split(",") if o.strip()]

    @property
    def mfa_roles(self) -> set[str]:
        return {r.strip() for r in self.mfa_required_roles.split(",") if r.strip()}

    def problems(self) -> list[str]:
        """What makes this configuration unsafe for production."""
        if self.environment != "production":
            return []
        out = []
        if self.session_secret.get_secret_value() == DEV_SECRET:
            out.append("SESSION_SECRET is still the development value")
        if (
            not self.secrets_encryption_key
            or len(self.secrets_encryption_key.get_secret_value()) < 32
        ):
            out.append("SECRETS_ENCRYPTION_KEY must be set (32+ characters)")
        if self.auth_mode == "local" and not self.allow_local_auth_in_production:
            out.append("AUTH_MODE must be supabase in production")
        if self.auth_mode == "supabase" and not (self.supabase_url and self.supabase_anon_key):
            out.append("SUPABASE_URL and SUPABASE_ANON_KEY are required")
        if not self.public_base_url.startswith("https://"):
            out.append("PUBLIC_BASE_URL must be an https address")
        if self.allow_private_provider_urls:
            out.append("ALLOW_PRIVATE_PROVIDER_URLS must be false")
        if any(o == "*" or o.startswith("http://") for o in self.origins):
            out.append("CORS_ORIGINS must list https addresses only")
        return out


@lru_cache
def get_settings() -> Settings:
    return Settings()
