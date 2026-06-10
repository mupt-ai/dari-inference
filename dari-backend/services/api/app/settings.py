"""Application settings for the Dari API service."""

from __future__ import annotations

from functools import lru_cache
import json
import logging
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import AliasChoices, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from agent_host.contracts import (
    DEFAULT_SANDBOX_TIMEOUT_SECONDS,
    DEFAULT_SESSION_IDLE_TIMEOUT_SECONDS,
)
from agent_host.domain import DEFAULT_MAX_SOURCE_SNAPSHOT_ARCHIVE_SIZE_BYTES


class Settings(BaseSettings):
    """Typed application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    host: str = Field(
        default="0.0.0.0",
        validation_alias=AliasChoices("HOST", "DARI_HOST"),
    )
    port: int = Field(
        default=8080,
        validation_alias=AliasChoices("PORT", "DARI_PORT"),
    )
    log_level: str = Field(
        default="INFO",
        validation_alias=AliasChoices("LOG_LEVEL", "DARI_LOG_LEVEL"),
    )
    reload: bool = Field(
        default=False,
        validation_alias="RELOAD",
    )
    api_title: str = "Dari API"
    api_version: str = "0.1.0"
    docs_enabled: bool | None = Field(
        default=None,
        validation_alias=AliasChoices("DOCS_ENABLED", "DARI_DOCS_ENABLED"),
    )
    openapi_enabled: bool | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "OPENAPI_ENABLED",
            "DARI_OPENAPI_ENABLED",
        ),
    )
    cors_allow_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=list,
        validation_alias=AliasChoices(
            "CORS_ALLOW_ORIGINS",
            "DARI_CORS_ALLOW_ORIGINS",
        ),
    )
    request_id_header: str = Field(
        default="X-Request-Id",
        validation_alias=AliasChoices(
            "REQUEST_ID_HEADER",
            "DARI_REQUEST_ID_HEADER",
        ),
    )
    dari_env: Literal["local", "dev", "prod"] = Field(
        default="dev",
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
        validation_alias="SENTRY_TRACES_SAMPLE_RATE",
    )
    public_api_base_url: str | None = Field(
        default=None,
        validation_alias="PUBLIC_API_BASE_URL",
    )
    supabase_url: str | None = Field(
        default=None,
        validation_alias="SUPABASE_URL",
    )
    supabase_publishable_key: str | None = Field(
        default=None,
        validation_alias="SUPABASE_PUBLISHABLE_KEY",
    )
    resend_api_key: str | None = Field(
        default=None,
        validation_alias="RESEND_API_KEY",
    )
    invitation_email_from: str = "Dari <noreply@dari.dev>"
    source_snapshot_store_backend: Literal["memory", "filesystem", "gcs"] | None = (
        Field(
            default=None,
            validation_alias=AliasChoices(
                "SOURCE_SNAPSHOT_STORE_BACKEND",
                "DARI_SOURCE_SNAPSHOT_STORE_BACKEND",
            ),
        )
    )
    source_snapshot_bucket: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "SOURCE_SNAPSHOT_BUCKET",
            "GCS_BUCKET",
        ),
    )
    source_snapshot_filesystem_root: str = Field(
        default="/tmp/agent-host-object-store",
        validation_alias="SOURCE_SNAPSHOT_FILESYSTEM_ROOT",
    )
    file_bucket: str | None = Field(
        default=None,
        validation_alias="FILE_BUCKET",
    )
    file_upload_max_size_bytes: int = Field(
        default=50 * 1024 * 1024,
        validation_alias="FILE_UPLOAD_MAX_SIZE_BYTES",
    )
    source_snapshot_upload_url_ttl_seconds: int = Field(
        default=900,
        validation_alias=AliasChoices(
            "SOURCE_SNAPSHOT_UPLOAD_URL_TTL_SECONDS",
            "DARI_SOURCE_SNAPSHOT_UPLOAD_URL_TTL_SECONDS",
        ),
    )
    source_snapshot_max_size_bytes: int = Field(
        default=DEFAULT_MAX_SOURCE_SNAPSHOT_ARCHIVE_SIZE_BYTES,
        validation_alias="SOURCE_SNAPSHOT_MAX_SIZE_BYTES",
    )
    prepared_runtime_builder_backend: Literal["auto", "e2b", "modal", "memory"] = Field(
        default="auto",
        validation_alias="PREPARED_RUNTIME_BUILDER_BACKEND",
    )
    temporal_address: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "TEMPORAL_ADDRESS",
            "DARI_TEMPORAL_ADDRESS",
        ),
    )
    temporal_namespace: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "TEMPORAL_NAMESPACE",
            "DARI_TEMPORAL_NAMESPACE",
        ),
    )
    temporal_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "TEMPORAL_API_KEY",
            "DARI_TEMPORAL_API_KEY",
        ),
    )
    temporal_task_queue: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "TEMPORAL_TASK_QUEUE",
            "DARI_TEMPORAL_TASK_QUEUE",
        ),
    )
    temporal_client_backend: Literal["temporal", "in_memory", "disabled"] | None = (
        Field(
            default=None,
            validation_alias="TEMPORAL_CLIENT_BACKEND",
        )
    )
    database_backend: Literal["postgres", "sqlite_memory"] = Field(
        default="postgres",
        validation_alias="DATABASE_BACKEND",
    )
    allow_test_api_keys: bool = Field(
        default=False,
        validation_alias="ALLOW_TEST_API_KEYS",
    )
    auto_approve_new_users: bool = Field(
        default=False,
        validation_alias="DARI_AUTO_APPROVE_NEW_USERS",
    )
    credentials_cipher_backend: Literal["kms", "insecure"] = Field(
        default="kms",
        validation_alias="CREDENTIALS_CIPHER_BACKEND",
    )
    credentials_kms_key_name: str | None = Field(
        default=None,
        validation_alias="CREDENTIALS_KMS_KEY_NAME",
    )
    session_sandbox_backend: Literal["e2b", "modal", "local"] = Field(
        default="e2b",
        validation_alias="SESSION_SANDBOX_BACKEND",
    )
    local_runtime_sandbox_root: str | None = Field(
        default=None,
        validation_alias="LOCAL_RUNTIME_SANDBOX_ROOT",
    )
    session_workflow_continue_as_new_after_messages: int = Field(
        default=100,
        validation_alias="SESSION_WORKFLOW_CONTINUE_AS_NEW_AFTER_MESSAGES",
    )
    session_workflow_run_timeout_seconds: int = Field(
        default=90_000,
        validation_alias="SESSION_WORKFLOW_RUN_TIMEOUT_SECONDS",
    )
    posthog_api_key: str | None = Field(
        default=None,
        validation_alias="POSTHOG_API_KEY",
    )
    posthog_host: str = Field(
        default="https://us.i.posthog.com",
        validation_alias="POSTHOG_HOST",
    )
    openrouter_api_key: str | None = Field(
        default=None,
        validation_alias="OPENROUTER_API_KEY",
    )
    openai_api_key: str | None = Field(
        default=None,
        validation_alias="OPENAI_API_KEY",
    )
    anthropic_api_key: str | None = Field(
        default=None,
        validation_alias="ANTHROPIC_API_KEY",
    )
    e2b_api_key: str | None = Field(
        default=None,
        validation_alias="E2B_API_KEY",
    )
    modal_token: str | None = Field(
        default=None,
        validation_alias="MODAL_TOKEN",
    )
    web_app_url: str | None = Field(
        default=None,
        validation_alias="DARI_WEB_APP_URL",
    )
    stripe_secret_key: str | None = Field(
        default=None,
        validation_alias="STRIPE_SECRET_KEY",
    )
    stripe_webhook_secret: str | None = Field(
        default=None,
        validation_alias="STRIPE_WEBHOOK_SECRET",
    )
    stripe_monthly_subscription_price_id: str | None = Field(
        default=None,
        validation_alias="STRIPE_MONTHLY_SUBSCRIPTION_PRICE_ID",
    )
    routing_internal_token: str | None = Field(
        default=None,
        validation_alias="DARI_ROUTING_INTERNAL_TOKEN",
    )
    routing_log_bucket: str | None = Field(
        default=None,
        validation_alias="ROUTING_LOG_BUCKET",
    )

    @field_validator("cors_allow_origins", mode="before")
    @classmethod
    def parse_cors_allow_origins(cls, value: object) -> object:
        """Support comma-separated origins from environment variables."""
        if value in (None, "", []):
            return []
        if isinstance(value, str):
            stripped = value.strip()
            if stripped.startswith("["):
                decoded = json.loads(stripped)
                if not isinstance(decoded, list):
                    msg = "CORS_ALLOW_ORIGINS JSON value must be a list"
                    raise ValueError(msg)
                return decoded
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("log_level", mode="before")
    @classmethod
    def normalize_log_level(cls, value: object) -> object:
        """Normalize and validate log levels before logging is configured."""
        if not isinstance(value, str):
            return value
        normalized = value.upper()
        if normalized not in logging.getLevelNamesMapping():
            msg = f"Unsupported log level: {value}"
            raise ValueError(msg)
        return normalized

    @field_validator("public_api_base_url", mode="before")
    @classmethod
    def normalize_public_api_base_url(cls, value: object) -> object:
        """Normalize a configured public API origin used for absolute URLs."""
        if value in (None, ""):
            return None
        if not isinstance(value, str):
            return value

        normalized = value.strip().rstrip("/")
        parsed = urlsplit(normalized)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.path not in ("", "/")
            or parsed.query
            or parsed.fragment
        ):
            msg = "PUBLIC_API_BASE_URL must be an absolute http(s) origin"
            raise ValueError(msg)
        return normalized

    @field_validator("supabase_url", "web_app_url", mode="before")
    @classmethod
    def normalize_origin_url(cls, value: object) -> object:
        """Normalize a configured absolute URL origin."""
        if value in (None, ""):
            return None
        if not isinstance(value, str):
            return value

        normalized = value.strip().rstrip("/")
        parsed = urlsplit(normalized)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.path not in ("", "/")
            or parsed.query
            or parsed.fragment
        ):
            msg = "Configured URL origins must be absolute http(s) origins"
            raise ValueError(msg)
        return normalized

    @field_validator(
        "supabase_publishable_key",
        "resend_api_key",
        "routing_internal_token",
        mode="before",
    )
    @classmethod
    def normalize_secret_like_values(cls, value: object) -> object:
        """Treat empty secret-like config values as unconfigured."""
        if value in (None, ""):
            return None
        if not isinstance(value, str):
            return value
        normalized = value.strip()
        return normalized or None

    @field_validator(
        "stripe_secret_key",
        "stripe_webhook_secret",
        "stripe_monthly_subscription_price_id",
        mode="before",
    )
    @classmethod
    def normalize_optional_stripe_config(cls, value: object) -> object:
        """Treat empty Stripe config values as unconfigured."""
        if value in (None, ""):
            return None
        if not isinstance(value, str):
            return value
        normalized = value.strip()
        return normalized or None

    @model_validator(mode="after")
    def apply_defaults_and_validate(self) -> "Settings":
        """Apply explicit defaults and validate backend-specific requirements."""
        if self.docs_enabled is None:
            self.docs_enabled = False
        if self.openapi_enabled is None:
            self.openapi_enabled = False
        if self.source_snapshot_store_backend is None:
            if self.source_snapshot_bucket is None:
                raise ValueError(
                    "SOURCE_SNAPSHOT_STORE_BACKEND is required unless "
                    "SOURCE_SNAPSHOT_BUCKET is set."
                )
            self.source_snapshot_store_backend = "gcs"
        if (
            self.source_snapshot_store_backend in {"filesystem", "gcs"}
            and self.source_snapshot_bucket is None
        ):
            raise ValueError(
                "SOURCE_SNAPSHOT_BUCKET is required for filesystem and gcs storage."
            )
        if self.file_bucket is None:
            self.file_bucket = self.source_snapshot_bucket
        if self.file_upload_max_size_bytes <= 0:
            raise ValueError("FILE_UPLOAD_MAX_SIZE_BYTES must be positive")
        if self.source_snapshot_max_size_bytes <= 0:
            raise ValueError("SOURCE_SNAPSHOT_MAX_SIZE_BYTES must be positive")
        if self.temporal_task_queue is None:
            self.temporal_task_queue = "dari-sessions"
        if self.temporal_client_backend is None:
            self.temporal_client_backend = (
                "temporal" if self.temporal_configured else "disabled"
            )
        if self.session_workflow_continue_as_new_after_messages <= 0:
            raise ValueError(
                "SESSION_WORKFLOW_CONTINUE_AS_NEW_AFTER_MESSAGES must be positive"
            )
        if (
            self.session_workflow_run_timeout_seconds
            <= self.session_idle_timeout_seconds
        ):
            raise ValueError(
                "session_workflow_run_timeout_seconds must exceed "
                "session_idle_timeout_seconds"
            )
        if (self.temporal_address is None) != (self.temporal_namespace is None):
            msg = "TEMPORAL_ADDRESS and TEMPORAL_NAMESPACE must be set together"
            raise ValueError(msg)
        if self.temporal_client_backend == "temporal" and not self.temporal_configured:
            raise ValueError(
                "TEMPORAL_ADDRESS and TEMPORAL_NAMESPACE are required for TEMPORAL_CLIENT_BACKEND=temporal."
            )
        if (self.supabase_url is None) != (self.supabase_publishable_key is None):
            msg = "SUPABASE_URL and SUPABASE_PUBLISHABLE_KEY must be set together"
            raise ValueError(msg)
        if self.resend_api_key is not None and self.web_app_url is None:
            msg = "DARI_WEB_APP_URL is required when RESEND_API_KEY is set"
            raise ValueError(msg)
        if (
            self.credentials_cipher_backend == "kms"
            and self.credentials_kms_key_name is None
        ):
            raise ValueError("CREDENTIALS_KMS_KEY_NAME is required.")
        if self.is_prod:
            self._validate_production_policy()
        return self

    def _validate_production_policy(self) -> None:
        unsafe: list[str] = []
        if self.allow_test_api_keys:
            unsafe.append("ALLOW_TEST_API_KEYS must be false")
        if self.auto_approve_new_users:
            unsafe.append("DARI_AUTO_APPROVE_NEW_USERS must be false")
        if self.credentials_cipher_backend != "kms":
            unsafe.append("CREDENTIALS_CIPHER_BACKEND must be kms")
        if self.source_snapshot_store_backend in {"memory", "filesystem"}:
            unsafe.append("SOURCE_SNAPSHOT_STORE_BACKEND must be gcs")
        if self.session_sandbox_backend == "local":
            unsafe.append("SESSION_SANDBOX_BACKEND must not be local")
        if self.prepared_runtime_builder_backend == "memory":
            unsafe.append("PREPARED_RUNTIME_BUILDER_BACKEND must not be memory")
        if self.temporal_client_backend != "temporal":
            unsafe.append("TEMPORAL_CLIENT_BACKEND must be temporal")
        if self.database_backend != "postgres":
            unsafe.append("DATABASE_BACKEND must be postgres")
        if unsafe:
            raise ValueError("Unsafe production configuration: " + "; ".join(unsafe))

    @property
    def sandbox_timeout_seconds(self) -> int:
        """Return the fixed provider sandbox idle timeout."""
        return DEFAULT_SANDBOX_TIMEOUT_SECONDS

    @property
    def session_idle_timeout_seconds(self) -> int:
        """Return the fixed Temporal session workflow idle timeout."""
        return DEFAULT_SESSION_IDLE_TIMEOUT_SECONDS

    @property
    def temporal_configured(self) -> bool:
        """Return whether the service has enough config to use Temporal."""
        return self.temporal_address is not None and self.temporal_namespace is not None

    @property
    def is_prod(self) -> bool:
        """Return whether this service is running with production policy."""
        return self.dari_env == "prod"

    @property
    def supabase_configured(self) -> bool:
        """Return whether Supabase auth bootstrap is configured."""
        return (
            self.supabase_url is not None and self.supabase_publishable_key is not None
        )

    @property
    def resend_invitation_email_configured(self) -> bool:
        """Return whether Resend can send organization invitation emails."""
        return self.resend_api_key is not None

    @property
    def supabase_auth_url(self) -> str:
        """Return the Supabase auth base URL."""
        if self.supabase_url is None:
            raise RuntimeError("SUPABASE_URL is not configured.")
        return f"{self.supabase_url}/auth/v1"

    @property
    def supabase_openid_configuration_url(self) -> str:
        """Return the Supabase OIDC discovery endpoint."""
        return f"{self.supabase_auth_url}/.well-known/openid-configuration"

    @property
    def supabase_jwks_url(self) -> str:
        """Return the Supabase JWKS endpoint."""
        return f"{self.supabase_auth_url}/.well-known/jwks.json"

    @property
    def credential_encryption_configured(self) -> bool:
        """Return whether Cloud KMS credential encryption is configured."""
        return self.credentials_cipher_backend == "kms"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached settings object for process-wide reuse."""
    return Settings()
