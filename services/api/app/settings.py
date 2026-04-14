"""Application settings for the Dari API service."""

from __future__ import annotations

from functools import lru_cache
import json
import logging
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import AliasChoices, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    """Typed application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    app_env: Literal["dev", "prod", "test"] = Field(
        default="prod",
        validation_alias=AliasChoices("APP_ENV", "DARI_APP_ENV"),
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
    source_snapshot_store_backend: Literal["memory", "gcs"] | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "SOURCE_SNAPSHOT_STORE_BACKEND",
            "DARI_SOURCE_SNAPSHOT_STORE_BACKEND",
        ),
    )
    source_snapshot_bucket: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "SOURCE_SNAPSHOT_BUCKET",
            "GCS_BUCKET",
        ),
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
    runtime_image_repository_url: str | None = Field(
        default=None,
        validation_alias="RUNTIME_IMAGE_REPOSITORY_URL",
    )
    runtime_image_build_service_account_email: str | None = Field(
        default=None,
        validation_alias="RUNTIME_IMAGE_BUILD_SERVICE_ACCOUNT_EMAIL",
    )
    prepared_runtime_registry_service_account_json: str | None = Field(
        default=None,
        validation_alias="PREPARED_RUNTIME_REGISTRY_SERVICE_ACCOUNT_JSON",
    )
    runtime_image_build_timeout_seconds: int = Field(
        default=1800,
        validation_alias="RUNTIME_IMAGE_BUILD_TIMEOUT_SECONDS",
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
    pi_kernel_temporal_task_queue: str | None = Field(
        default=None,
        validation_alias="PI_KERNEL_TEMPORAL_TASK_QUEUE",
    )
    credentials_kms_key_name: str | None = Field(
        default=None,
        validation_alias="CREDENTIALS_KMS_KEY_NAME",
    )
    e2b_template: str | None = Field(
        default=None,
        validation_alias="E2B_TEMPLATE",
    )
    sandbox_timeout_seconds: int = Field(
        default=1800,
        validation_alias="SANDBOX_TIMEOUT_SECONDS",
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

    @field_validator("supabase_url", mode="before")
    @classmethod
    def normalize_supabase_url(cls, value: object) -> object:
        """Normalize a configured Supabase project URL."""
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
            msg = "SUPABASE_URL must be an absolute http(s) origin"
            raise ValueError(msg)
        return normalized

    @field_validator("supabase_publishable_key", mode="before")
    @classmethod
    def normalize_supabase_publishable_key(cls, value: object) -> object:
        """Treat empty publishable-key values as unconfigured."""
        if value in (None, ""):
            return None
        if not isinstance(value, str):
            return value
        normalized = value.strip()
        return normalized or None

    @field_validator("prepared_runtime_registry_service_account_json", mode="before")
    @classmethod
    def normalize_prepared_runtime_registry_service_account_json(
        cls, value: object
    ) -> object:
        """Treat empty prepared-runtime registry credentials as unconfigured."""
        if value in (None, ""):
            return None
        if not isinstance(value, str):
            return value
        normalized = value.strip()
        return normalized or None

    @model_validator(mode="after")
    def apply_environment_defaults(self) -> "Settings":
        """Use prod-safe defaults unless callers explicitly opt into dev mode."""
        if self.docs_enabled is None:
            self.docs_enabled = self.app_env == "dev"
        if self.openapi_enabled is None:
            self.openapi_enabled = self.app_env == "dev"
        if self.source_snapshot_store_backend is None:
            self.source_snapshot_store_backend = (
                "gcs" if self.source_snapshot_bucket else "memory"
            )
        if self.source_snapshot_bucket is None:
            self.source_snapshot_bucket = f"dari-source-snapshots-{self.app_env}"
        if self.file_bucket is None:
            self.file_bucket = self.source_snapshot_bucket
        if self.file_upload_max_size_bytes <= 0:
            raise ValueError("FILE_UPLOAD_MAX_SIZE_BYTES must be positive")
        if self.runtime_image_build_timeout_seconds <= 0:
            raise ValueError("RUNTIME_IMAGE_BUILD_TIMEOUT_SECONDS must be positive")
        if self.temporal_task_queue is None:
            self.temporal_task_queue = f"dari-sessions-{self.app_env}"
        if self.pi_kernel_temporal_task_queue is None:
            self.pi_kernel_temporal_task_queue = f"dari-pi-kernel-{self.app_env}"
        if self.sandbox_timeout_seconds <= 0:
            raise ValueError("SANDBOX_TIMEOUT_SECONDS must be positive")
        if self.app_env != "test":
            if self.runtime_image_repository_url is None:
                raise ValueError("RUNTIME_IMAGE_REPOSITORY_URL is required.")
            if self.runtime_image_build_service_account_email is None:
                raise ValueError(
                    "RUNTIME_IMAGE_BUILD_SERVICE_ACCOUNT_EMAIL is required."
                )
            if self.prepared_runtime_registry_service_account_json is None:
                raise ValueError(
                    "PREPARED_RUNTIME_REGISTRY_SERVICE_ACCOUNT_JSON is required."
                )
        if (self.temporal_address is None) != (self.temporal_namespace is None):
            msg = "TEMPORAL_ADDRESS and TEMPORAL_NAMESPACE must be set together"
            raise ValueError(msg)
        if (self.supabase_url is None) != (self.supabase_publishable_key is None):
            msg = "SUPABASE_URL and SUPABASE_PUBLISHABLE_KEY must be set together"
            raise ValueError(msg)
        return self

    @property
    def temporal_configured(self) -> bool:
        """Return whether the service has enough config to use Temporal."""
        return self.temporal_address is not None and self.temporal_namespace is not None

    @property
    def supabase_configured(self) -> bool:
        """Return whether Supabase auth bootstrap is configured."""
        return (
            self.supabase_url is not None and self.supabase_publishable_key is not None
        )

    @property
    def supabase_auth_url(self) -> str:
        """Return the Supabase auth base URL."""
        if self.supabase_url is None:
            raise RuntimeError("SUPABASE_URL is not configured.")
        return f"{self.supabase_url}/auth/v1"

    @property
    def supabase_jwks_url(self) -> str:
        """Return the Supabase JWKS endpoint."""
        return f"{self.supabase_auth_url}/.well-known/jwks.json"

    @property
    def credential_encryption_configured(self) -> bool:
        """Return whether Cloud KMS credential encryption is configured."""
        return self.credentials_kms_key_name is not None


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached settings object for process-wide reuse."""
    return Settings()
