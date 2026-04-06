"""Application settings for the Dari API service."""

from __future__ import annotations

from functools import lru_cache
import json
import logging
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator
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
        validation_alias="APP_ENV",
    )
    host: str = Field(
        default="0.0.0.0",
        validation_alias="HOST",
    )
    port: int = Field(
        default=8080,
        validation_alias="PORT",
    )
    log_level: str = Field(
        default="INFO",
        validation_alias="LOG_LEVEL",
    )
    api_title: str = "Dari API"
    api_version: str = "0.1.0"
    docs_enabled: bool | None = Field(
        default=None,
        validation_alias="DOCS_ENABLED",
    )
    openapi_enabled: bool | None = Field(
        default=None,
        validation_alias="OPENAPI_ENABLED",
    )
    cors_allow_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=list,
        validation_alias="CORS_ALLOW_ORIGINS",
    )
    request_id_header: str = Field(
        default="X-Request-Id",
        validation_alias="REQUEST_ID_HEADER",
    )
    source_snapshot_store_backend: Literal["memory", "gcs"] | None = Field(
        default=None,
        validation_alias="SOURCE_SNAPSHOT_STORE_BACKEND",
    )
    source_snapshot_bucket: str | None = Field(
        default=None,
        validation_alias="SOURCE_SNAPSHOT_BUCKET",
    )
    source_snapshot_upload_url_ttl_seconds: int = Field(
        default=900,
        validation_alias="SOURCE_SNAPSHOT_UPLOAD_URL_TTL_SECONDS",
    )
    temporal_address: str = Field(validation_alias="TEMPORAL_ADDRESS")
    temporal_namespace: str = Field(validation_alias="TEMPORAL_NAMESPACE")
    temporal_api_key: str | None = Field(
        default=None,
        validation_alias="TEMPORAL_API_KEY",
    )
    temporal_task_queue: str | None = Field(
        default=None,
        validation_alias="TEMPORAL_TASK_QUEUE",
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
        if self.temporal_task_queue is None:
            self.temporal_task_queue = f"dari-sessions-{self.app_env}"
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached settings object for process-wide reuse."""
    return Settings()
