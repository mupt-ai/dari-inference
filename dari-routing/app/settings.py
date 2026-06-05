"""Application settings for the Dari routing service."""

from __future__ import annotations

from functools import lru_cache
from typing import Annotated, Literal

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from agent_host.db import DbSettings
from app.core.request_limits import DEFAULT_REQUEST_LIMITS, RequestLimitConfig


class Settings(BaseSettings):
    """Typed routing-service settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    host: str = Field(
        default="0.0.0.0",
        validation_alias=AliasChoices("HOST", "DARI_ROUTING_HOST"),
    )
    port: int = Field(
        default=8080,
        validation_alias=AliasChoices("PORT", "DARI_ROUTING_PORT"),
    )
    log_level: str = Field(
        default="INFO",
        validation_alias=AliasChoices("LOG_LEVEL", "DARI_ROUTING_LOG_LEVEL"),
    )
    reload: bool = Field(default=False, validation_alias="RELOAD")
    api_title: str = "Dari Routing API"
    api_version: str = "0.1.0"
    docs_enabled: bool = Field(
        default=True, validation_alias="DARI_ROUTING_DOCS_ENABLED"
    )
    openapi_enabled: bool = Field(
        default=True,
        validation_alias="DARI_ROUTING_OPENAPI_ENABLED",
    )
    cors_allow_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=list,
        validation_alias=AliasChoices(
            "CORS_ALLOW_ORIGINS",
            "DARI_ROUTING_CORS_ALLOW_ORIGINS",
        ),
    )
    request_id_header: str = Field(
        default="X-Request-Id",
        validation_alias=AliasChoices(
            "REQUEST_ID_HEADER",
            "DARI_ROUTING_REQUEST_ID_HEADER",
        ),
    )
    dari_env: Literal["local", "dev", "prod"] = Field(
        default="local",
        validation_alias="DARI_ENV",
    )
    sentry_dsn: str | None = Field(
        default=None,
        validation_alias="SENTRY_DSN",
    )
    sentry_release: str | None = Field(
        default=None,
        validation_alias=AliasChoices("SENTRY_RELEASE", "GIT_SHA"),
    )
    sentry_traces_sample_rate: float = Field(
        default=0.1,
        ge=0,
        le=1,
        validation_alias="SENTRY_TRACES_SAMPLE_RATE",
    )
    pi_ai_import: str = Field(
        default="@mupt-ai/pi-ai",
        validation_alias="DARI_PI_AI_IMPORT",
    )
    pi_runner_timeout_seconds: int = Field(
        default=1800,
        gt=0,
        validation_alias="DARI_PI_RUNNER_TIMEOUT_SECONDS",
    )
    max_request_body_bytes: int = Field(
        default=DEFAULT_REQUEST_LIMITS.max_request_body_bytes,
        gt=0,
        validation_alias="DARI_ROUTING_MAX_REQUEST_BODY_BYTES",
    )
    max_total_text_bytes: int = Field(
        default=DEFAULT_REQUEST_LIMITS.max_total_text_bytes,
        gt=0,
        validation_alias="DARI_ROUTING_MAX_TOTAL_TEXT_BYTES",
    )
    max_data_url_image_bytes: int = Field(
        default=DEFAULT_REQUEST_LIMITS.max_data_url_image_bytes,
        gt=0,
        validation_alias="DARI_ROUTING_MAX_DATA_URL_IMAGE_BYTES",
    )
    max_tools_bytes: int = Field(
        default=DEFAULT_REQUEST_LIMITS.max_tools_bytes,
        gt=0,
        validation_alias="DARI_ROUTING_MAX_TOOLS_BYTES",
    )
    max_routing_bytes: int = Field(
        default=DEFAULT_REQUEST_LIMITS.max_routing_bytes,
        gt=0,
        validation_alias="DARI_ROUTING_MAX_ROUTING_BYTES",
    )
    max_metadata_pairs: int = Field(
        default=DEFAULT_REQUEST_LIMITS.max_metadata_pairs,
        gt=0,
        validation_alias="DARI_ROUTING_MAX_METADATA_PAIRS",
    )
    max_metadata_key_chars: int = Field(
        default=DEFAULT_REQUEST_LIMITS.max_metadata_key_chars,
        gt=0,
        validation_alias="DARI_ROUTING_MAX_METADATA_KEY_CHARS",
    )
    max_metadata_value_chars: int = Field(
        default=DEFAULT_REQUEST_LIMITS.max_metadata_value_chars,
        gt=0,
        validation_alias="DARI_ROUTING_MAX_METADATA_VALUE_CHARS",
    )
    routing_auth_required: bool = Field(
        default=True,
        validation_alias="DARI_ROUTING_AUTH_REQUIRED",
    )
    routing_selector_provider_api_key: str | None = Field(
        default=None,
        validation_alias="DARI_ROUTING_SELECTOR_PROVIDER_API_KEY",
    )
    supabase_url: str | None = Field(
        default=None,
        validation_alias=AliasChoices("SUPABASE_URL", "DARI_SUPABASE_URL"),
    )
    supabase_publishable_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "SUPABASE_PUBLISHABLE_KEY",
            "DARI_SUPABASE_PUBLISHABLE_KEY",
        ),
    )
    database_url: str | None = Field(
        default=None,
        validation_alias="DATABASE_URL",
    )
    database_host: str | None = Field(
        default=None,
        validation_alias="DATABASE_HOST",
    )
    database_port: int = Field(
        default=5432,
        validation_alias="DATABASE_PORT",
    )
    database_name: str | None = Field(
        default=None,
        validation_alias="DATABASE_NAME",
    )
    database_user: str | None = Field(
        default=None,
        validation_alias="DATABASE_USER",
    )
    database_password: str | None = Field(
        default=None,
        validation_alias="DATABASE_PASSWORD",
    )

    @property
    def supabase_configured(self) -> bool:
        """Return whether Supabase user JWT verification can be enabled."""
        return self.supabase_url is not None

    @property
    def supabase_login_configured(self) -> bool:
        """Return whether browser login config can be exposed."""
        return (
            self.supabase_url is not None and self.supabase_publishable_key is not None
        )

    @property
    def supabase_openid_configuration_url(self) -> str:
        """Return the Supabase OIDC discovery URL."""
        if self.supabase_url is None:
            raise RuntimeError("Supabase URL is not configured.")
        return (
            f"{self.supabase_url.rstrip('/')}/auth/v1/.well-known/openid-configuration"
        )

    @property
    def supabase_jwks_url(self) -> str:
        """Return the Supabase JWKS URL."""
        if self.supabase_url is None:
            raise RuntimeError("Supabase URL is not configured.")
        return f"{self.supabase_url.rstrip('/')}/auth/v1/.well-known/jwks.json"

    @property
    def database_configured(self) -> bool:
        """Return whether database settings are present."""
        if self.database_url is not None:
            return True
        return all(
            value is not None
            for value in (
                self.database_host,
                self.database_name,
                self.database_user,
                self.database_password,
            )
        )

    def db_settings(self) -> DbSettings:
        """Build shared DB settings from routing-service settings."""
        return DbSettings(
            database_url=self.database_url,
            host=self.database_host,
            port=self.database_port,
            name=self.database_name,
            user=self.database_user,
            password=self.database_password,
        )

    def request_limit_config(self) -> RequestLimitConfig:
        """Build public ingress request limit settings."""
        return RequestLimitConfig(
            max_request_body_bytes=self.max_request_body_bytes,
            max_total_text_bytes=self.max_total_text_bytes,
            max_data_url_image_bytes=self.max_data_url_image_bytes,
            max_tools_bytes=self.max_tools_bytes,
            max_routing_bytes=self.max_routing_bytes,
            max_metadata_pairs=self.max_metadata_pairs,
            max_metadata_key_chars=self.max_metadata_key_chars,
            max_metadata_value_chars=self.max_metadata_value_chars,
        )

    @field_validator("cors_allow_origins", mode="before")
    @classmethod
    def parse_cors_allow_origins(cls, value: object) -> object:
        """Support comma-separated origins from environment variables."""
        if value in (None, "", []):
            return []
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @field_validator(
        "supabase_url",
        "supabase_publishable_key",
        "database_url",
        "database_host",
        "database_name",
        "database_user",
        "database_password",
        "sentry_dsn",
        "sentry_release",
        "routing_selector_provider_api_key",
        mode="before",
    )
    @classmethod
    def parse_optional_string(cls, value: object) -> object:
        """Treat empty environment strings as missing config."""
        if isinstance(value, str):
            stripped = value.strip()
            return stripped or None
        return value

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, value: str) -> str:
        """Normalize accepted logging levels."""
        normalized = value.upper()
        allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        if normalized not in allowed:
            msg = f"log_level must be one of {', '.join(sorted(allowed))}"
            raise ValueError(msg)
        return normalized


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached process settings."""
    return Settings()
