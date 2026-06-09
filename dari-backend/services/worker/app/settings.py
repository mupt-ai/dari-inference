"""Settings for the Temporal session worker service."""

from __future__ import annotations

from functools import lru_cache
import logging
from typing import Literal

from pydantic import AliasChoices, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from agent_host.contracts import (
    DEFAULT_SANDBOX_TIMEOUT_SECONDS,
    DEFAULT_SESSION_IDLE_TIMEOUT_SECONDS,
)
from agent_host.domain import DEFAULT_MAX_SOURCE_SNAPSHOT_ARCHIVE_SIZE_BYTES


class Settings(BaseSettings):
    """Typed session worker settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    log_level: str = Field(
        default="INFO",
        validation_alias="LOG_LEVEL",
    )
    health_port: int = Field(
        default=8080,
        validation_alias="HEALTH_PORT",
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
    source_snapshot_store_backend: Literal["memory", "filesystem", "gcs"] | None = (
        Field(
            default=None,
            validation_alias="SOURCE_SNAPSHOT_STORE_BACKEND",
        )
    )
    source_snapshot_bucket: str | None = Field(
        default=None,
        validation_alias="SOURCE_SNAPSHOT_BUCKET",
    )
    source_snapshot_filesystem_root: str = Field(
        default="/tmp/agent-host-object-store",
        validation_alias="SOURCE_SNAPSHOT_FILESYSTEM_ROOT",
    )
    source_snapshot_max_size_bytes: int = Field(
        default=DEFAULT_MAX_SOURCE_SNAPSHOT_ARCHIVE_SIZE_BYTES,
        validation_alias="SOURCE_SNAPSHOT_MAX_SIZE_BYTES",
    )
    session_sandbox_backend: Literal["e2b", "modal", "local"] = Field(
        default="e2b",
        validation_alias="SESSION_SANDBOX_BACKEND",
    )
    local_runtime_sandbox_root: str | None = Field(
        default=None,
        validation_alias="LOCAL_RUNTIME_SANDBOX_ROOT",
    )
    prepared_runtime_builder_backend: Literal["auto", "e2b", "modal", "memory"] = Field(
        default="auto",
        validation_alias="PREPARED_RUNTIME_BUILDER_BACKEND",
    )
    credentials_cipher_backend: Literal["kms", "insecure"] = Field(
        default="kms",
        validation_alias="CREDENTIALS_CIPHER_BACKEND",
    )
    credentials_kms_key_name: str | None = Field(
        default=None,
        validation_alias="CREDENTIALS_KMS_KEY_NAME",
    )
    pi_runner_timeout_seconds: int = Field(
        default=1800,
        validation_alias="PI_RUNNER_TIMEOUT_SECONDS",
    )
    pi_ai_import: str | None = Field(
        default=None,
        validation_alias="PI_AI_IMPORT",
    )
    llm_provider_runner_path: str = Field(
        default="/app/services/worker/app/runtime_assets/llm_provider_runner.cjs",
        validation_alias="LLM_PROVIDER_RUNNER_PATH",
    )
    max_concurrent_activities: int = Field(
        default=20,
        validation_alias="MAX_CONCURRENT_ACTIVITIES",
    )
    max_concurrent_workflow_tasks: int = Field(
        default=20,
        validation_alias="MAX_CONCURRENT_WORKFLOW_TASKS",
    )
    dari_env: Literal["local", "dev", "prod"] = Field(
        default="dev",
        validation_alias="DARI_ENV",
    )
    public_api_base_url: str | None = Field(
        default=None,
        validation_alias="PUBLIC_API_BASE_URL",
    )
    routing_base_url: str | None = Field(
        default=None,
        validation_alias="DARI_ROUTING_URL",
    )
    routing_internal_token: str | None = Field(
        default=None,
        validation_alias="DARI_ROUTING_INTERNAL_TOKEN",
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

    @field_validator("routing_base_url", mode="before")
    @classmethod
    def normalize_base_url(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        stripped = value.strip().rstrip("/")
        return stripped or None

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

    @field_validator("pi_runner_timeout_seconds")
    @classmethod
    def validate_runner_timeout(cls, value: int) -> int:
        """Require a positive Pi runner timeout."""
        if value <= 0:
            msg = "PI_RUNNER_TIMEOUT_SECONDS must be positive"
            raise ValueError(msg)
        return value

    @field_validator("max_concurrent_activities", "max_concurrent_workflow_tasks")
    @classmethod
    def validate_concurrency_caps(cls, value: int) -> int:
        """Require a positive worker concurrency limit."""
        if value <= 0:
            msg = "worker concurrency caps must be positive"
            raise ValueError(msg)
        return value

    @model_validator(mode="after")
    def apply_defaults_and_validate(self) -> "Settings":
        """Apply defaults and validate backend-specific requirements."""
        if self.temporal_task_queue is None:
            self.temporal_task_queue = "dari-sessions"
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
        if self.source_snapshot_max_size_bytes <= 0:
            raise ValueError("SOURCE_SNAPSHOT_MAX_SIZE_BYTES must be positive")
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
        if self.credentials_cipher_backend != "kms":
            unsafe.append("CREDENTIALS_CIPHER_BACKEND must be kms")
        if self.source_snapshot_store_backend in {"memory", "filesystem"}:
            unsafe.append("SOURCE_SNAPSHOT_STORE_BACKEND must be gcs")
        if self.session_sandbox_backend == "local":
            unsafe.append("SESSION_SANDBOX_BACKEND must not be local")
        if self.prepared_runtime_builder_backend == "memory":
            unsafe.append("PREPARED_RUNTIME_BUILDER_BACKEND must not be memory")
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
    def is_prod(self) -> bool:
        """Return whether this service is running with production policy."""
        return self.dari_env == "prod"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached session worker settings object."""
    return Settings()
