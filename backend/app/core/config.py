"""Typed settings (T-004).

Settings are read from environment variables prefixed ``TJ_``. In staging and prod an optional
AWS Secrets Manager secret (``TJ_SECRETS_ID``) is merged in. Loading fails fast when a value
required for the environment is missing or unsafe.
"""

from __future__ import annotations

import json
from enum import StrEnum
from functools import lru_cache
from typing import Any

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict


class Environment(StrEnum):
    DEV = "dev"
    CI = "ci"
    STAGING = "staging"
    PROD = "prod"


class Surface(StrEnum):
    """API surfaces (design §3.1). Each is deployed separately with its own audience."""

    PARTNER = "partner"
    CUSTOMER = "customer"
    ADMIN = "admin"


class ConfigurationError(RuntimeError):
    """Raised when settings are unsafe or incomplete. The process must not start."""


class SecretsManagerSource(PydanticBaseSettingsSource):
    """Merges a JSON secret from AWS Secrets Manager when ``TJ_SECRETS_ID`` is set."""

    def __init__(self, settings_cls: type[BaseSettings], secrets_id: str | None) -> None:
        super().__init__(settings_cls)
        self._secrets_id = secrets_id

    def get_field_value(self, field: Any, field_name: str) -> tuple[Any, str, bool]:  # pragma: no cover
        return None, field_name, False

    def __call__(self) -> dict[str, Any]:
        if not self._secrets_id:
            return {}
        try:
            import boto3  # noqa: PLC0415 - optional dependency, only needed in AWS environments
        except ImportError as exc:  # pragma: no cover - environment problem
            raise ConfigurationError("TJ_SECRETS_ID is set but boto3 is not installed") from exc
        client = boto3.client("secretsmanager")
        payload = client.get_secret_value(SecretId=self._secrets_id)["SecretString"]
        data: dict[str, Any] = json.loads(payload)
        return data


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TJ_", extra="forbid", frozen=True)

    env: Environment = Environment.DEV
    secrets_id: str | None = None

    # Infrastructure (used from T-007 / T-011 / T-012 onwards)
    database_url: SecretStr | None = None
    migrator_database_url: SecretStr | None = None
    db_pool_size: int = Field(default=5, ge=1, le=50)
    db_max_overflow: int = Field(default=5, ge=0, le=50)
    redis_url: SecretStr | None = None
    amqp_url: SecretStr | None = None

    # Exact-origin CORS allow-lists per surface (REQ-SEC-004)
    partner_allowed_origins: list[str] = Field(default_factory=lambda: ["http://localhost:8080"])
    customer_allowed_origins: list[str] = Field(default_factory=lambda: ["http://localhost:8081"])
    admin_allowed_origins: list[str] = Field(default_factory=lambda: ["http://localhost:8082"])

    # Token audiences per surface (REQ-AUTH-023, REQ-SEC-015)
    # Audience identifiers, not secrets.
    partner_token_audience: str = "partner"  # noqa: S105
    customer_token_audience: str = "customer"  # noqa: S105
    admin_token_audience: str = "admin"  # noqa: S105

    max_request_body_bytes: int = Field(default=1_048_576, gt=0, le=10_485_760)
    otel_endpoint: str | None = None  # OTLP/HTTP collector base URL; unset disables export

    # ------------------------------------------------------------ object storage and scanning (T-016)
    s3_region: str = "ap-south-1"
    s3_endpoint_url: str | None = None  # MinIO locally; unset uses AWS
    s3_bucket_prefix: str = Field(default="tj", pattern=r"^[a-z0-9-]{2,30}$")
    clamav_host: str = "127.0.0.1"
    clamav_port: int = 3310

    # ------------------------------------------------------------ keys (Secrets Manager in deployed envs)
    # JSON object {kid: PEM-encoded EC P-256 private key}; the first entry signs, all verify.
    jwt_signing_keys: SecretStr | None = None
    # AWS KMS key for C3 field encryption (deployed). Dev/CI use local_data_key instead.
    kms_key_id: str | None = None
    local_data_key: SecretStr | None = None  # base64, 32 bytes
    blind_index_key: SecretStr | None = None  # base64, >= 32 bytes
    cursor_hmac_key: SecretStr | None = None  # base64, >= 32 bytes
    # Referrals (T-116): signs attribution tokens (base64, >= 32 bytes), and authenticates the
    # Cloudflare Worker's click calls. Without them in a deployed env, clicks fail closed (503) and
    # signups are not attributed.
    referral_token_key: SecretStr | None = None
    referral_edge_secret: SecretStr | None = None
    referral_link_base: str = "https://tijori.ai/r"
    referral_landing_url: str = "https://tijori.ai/join"

    # ------------------------------------------------------------ authentication (design §6)
    argon2_time_cost: int = Field(default=3, ge=1)
    argon2_memory_kib: int = Field(default=65_536, ge=8)
    argon2_parallelism: int = Field(default=4, ge=1)
    access_token_ttl_s: int = Field(default=600, ge=60, le=900)
    session_idle_timeout_s: int = Field(default=900, ge=60, le=1800)
    session_absolute_ttl_s: int = Field(default=43_200, ge=3600, le=86_400)
    elevated_risk_idle_timeout_s: int = Field(default=600, ge=60, le=1800)
    step_up_max_age_s: int = Field(default=300, ge=60, le=900)
    mfa_challenge_ttl_s: int = Field(default=300, ge=60, le=900)
    totp_issuer: str = "Tijori Partner"
    # ------------------------------------------------------------ public forms and admin surface (M2)
    turnstile_secret: SecretStr | None = None  # Cloudflare Turnstile; dev/ci use a stub verifier
    # Admin IdP (T-056): JWKS JSON with the admin token signing keys, and the issuer they carry.
    admin_jwks: str | None = None
    admin_token_issuer: str = "https://admin-idp.tijori.ai"  # noqa: S105 - an issuer URL
    # Core platform (T-071): JWKS of the core app's customer tokens, and their issuer.
    customer_jwks: str | None = None
    customer_token_issuer: str = "https://app.tijori.ai"  # noqa: S105 - an issuer URL

    webauthn_rp_id: str = "localhost"
    webauthn_origin: str = "http://localhost:8080"
    public_base_url: str = "http://localhost:8080"

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        secrets_id = env_settings().get("secrets_id")
        return (
            init_settings,
            env_settings,
            SecretsManagerSource(settings_cls, secrets_id if isinstance(secrets_id, str) else None),
        )

    @field_validator("partner_allowed_origins", "customer_allowed_origins", "admin_allowed_origins")
    @classmethod
    def _exact_origins_only(cls, origins: list[str]) -> list[str]:
        for origin in origins:
            if "*" in origin:
                raise ValueError("wildcard CORS origins are prohibited (REQ-SEC-004)")
            if not origin.startswith(("https://", "http://localhost", "http://127.0.0.1")):
                raise ValueError(f"origin must be https (or localhost in dev): {origin!r}")
            if origin.endswith("/"):
                raise ValueError(f"origin must not have a trailing slash: {origin!r}")
        return origins

    @model_validator(mode="after")
    def _environment_requirements(self) -> Settings:
        for surface in Surface:
            audience = self.token_audience(surface)
            if audience != surface.value and not audience.startswith(f"{surface.value}:"):
                raise ValueError(
                    f"{surface.value} surface audience must be '{surface.value}' or "
                    f"'{surface.value}:<qualifier>', got {audience!r} (REQ-SEC-015)"
                )
        if self.is_deployed:
            required = (
                "database_url",
                "redis_url",
                "amqp_url",
                "jwt_signing_keys",
                "kms_key_id",
                "blind_index_key",
                "cursor_hmac_key",
            )
            missing = [name for name in required if getattr(self, name) is None]
            if self.local_data_key is not None:
                raise ValueError("local_data_key must not be set in deployed environments; use kms_key_id")
            if self.argon2_memory_kib < 19_456 or self.argon2_time_cost < 2:
                raise ValueError("Argon2id parameters below the OWASP minimum (m=19 MiB, t=2)")
            if missing:
                raise ValueError(f"missing required settings for {self.env}: {', '.join(missing)}")
            for origins in (
                self.partner_allowed_origins,
                self.customer_allowed_origins,
                self.admin_allowed_origins,
            ):
                if any(not o.startswith("https://") for o in origins):
                    raise ValueError(f"non-https CORS origin configured in {self.env}")
        return self

    @property
    def is_deployed(self) -> bool:
        return self.env in (Environment.STAGING, Environment.PROD)

    @property
    def docs_enabled(self) -> bool:
        return self.env in (Environment.DEV, Environment.CI)

    def allowed_origins(self, surface: Surface) -> list[str]:
        return {
            Surface.PARTNER: self.partner_allowed_origins,
            Surface.CUSTOMER: self.customer_allowed_origins,
            Surface.ADMIN: self.admin_allowed_origins,
        }[surface]

    def token_audience(self, surface: Surface) -> str:
        return {
            Surface.PARTNER: self.partner_token_audience,
            Surface.CUSTOMER: self.customer_token_audience,
            Surface.ADMIN: self.admin_token_audience,
        }[surface]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    try:
        return Settings()
    except ValueError as exc:
        raise ConfigurationError(str(exc)) from exc
