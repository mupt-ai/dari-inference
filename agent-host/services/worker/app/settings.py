"""Settings for the Temporal session worker service."""

from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
import logging
from typing import Literal

from agent_host.execution.e2b.pricing import (
    DEFAULT_E2B_MEMORY_GB_USD_PER_SECOND,
    DEFAULT_E2B_VCPU_USD_PER_SECOND,
)
from pydantic import AliasChoices, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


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
    pi_kernel_temporal_task_queue: str | None = Field(
        default=None,
        validation_alias="PI_KERNEL_TEMPORAL_TASK_QUEUE",
    )
    session_idle_timeout_seconds: int = Field(
        default=86_400,
        validation_alias="SESSION_IDLE_TIMEOUT_SECONDS",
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
    session_sandbox_backend: Literal["e2b", "local"] = Field(
        default="e2b",
        validation_alias="SESSION_SANDBOX_BACKEND",
    )
    credentials_cipher_backend: Literal["kms", "insecure"] = Field(
        default="kms",
        validation_alias="CREDENTIALS_CIPHER_BACKEND",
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
    pi_runner_timeout_seconds: int = Field(
        default=1800,
        validation_alias="PI_RUNNER_TIMEOUT_SECONDS",
    )
    max_concurrent_activities: int = Field(
        default=20,
        validation_alias="MAX_CONCURRENT_ACTIVITIES",
    )
    max_concurrent_workflow_tasks: int = Field(
        default=20,
        validation_alias="MAX_CONCURRENT_WORKFLOW_TASKS",
    )
    dari_env: str = Field(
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
    posthog_api_key: str | None = Field(
        default=None,
        validation_alias="POSTHOG_API_KEY",
    )
    posthog_host: str = Field(
        default="https://us.i.posthog.com",
        validation_alias="POSTHOG_HOST",
    )
    dari_managed_openrouter_api_key: str | None = Field(
        default=None,
        validation_alias="DARI_MANAGED_OPENROUTER_API_KEY",
    )
    dari_managed_e2b_api_key: str | None = Field(
        default=None,
        validation_alias="DARI_MANAGED_E2B_API_KEY",
    )
    dari_managed_e2b_vcpu_usd_per_second: Decimal = Field(
        default=DEFAULT_E2B_VCPU_USD_PER_SECOND,
        validation_alias="DARI_MANAGED_E2B_VCPU_USD_PER_SECOND",
    )
    dari_managed_e2b_memory_gb_usd_per_second: Decimal = Field(
        default=DEFAULT_E2B_MEMORY_GB_USD_PER_SECOND,
        validation_alias="DARI_MANAGED_E2B_MEMORY_GB_USD_PER_SECOND",
    )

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

    @field_validator(
        "dari_managed_e2b_vcpu_usd_per_second",
        "dari_managed_e2b_memory_gb_usd_per_second",
    )
    @classmethod
    def validate_e2b_pricing_rate(cls, value: Decimal) -> Decimal:
        """Reject non-positive E2B pricing overrides instead of silently mispricing."""
        if value <= 0:
            raise ValueError("E2B pricing rates must be positive decimals.")
        return value

    @field_validator("session_idle_timeout_seconds")
    @classmethod
    def validate_idle_timeout(cls, value: int) -> int:
        """Require a positive idle timeout."""
        if value <= 0:
            msg = "SESSION_IDLE_TIMEOUT_SECONDS must be positive"
            raise ValueError(msg)
        return value

    @field_validator("pi_runner_timeout_seconds")
    @classmethod
    def validate_runner_timeout(cls, value: int) -> int:
        """Require a positive Pi runner timeout."""
        if value <= 0:
            msg = "PI_RUNNER_TIMEOUT_SECONDS must be positive"
            raise ValueError(msg)
        return value

    @field_validator("sandbox_timeout_seconds")
    @classmethod
    def validate_sandbox_timeout(cls, value: int) -> int:
        """Require a positive sandbox timeout."""
        if value <= 0:
            msg = "SANDBOX_TIMEOUT_SECONDS must be positive"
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
        if self.pi_kernel_temporal_task_queue is None:
            self.pi_kernel_temporal_task_queue = "dari-pi-kernel"
        if self.source_snapshot_store_backend is None:
            self.source_snapshot_store_backend = (
                "gcs" if self.source_snapshot_bucket else "memory"
            )
        if (
            self.source_snapshot_store_backend == "gcs"
            and self.source_snapshot_bucket is None
        ):
            raise ValueError("SOURCE_SNAPSHOT_BUCKET is required for gcs storage.")
        if (
            self.credentials_cipher_backend == "kms"
            and self.credentials_kms_key_name is None
        ):
            raise ValueError("CREDENTIALS_KMS_KEY_NAME is required.")
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached session worker settings object."""
    return Settings()
