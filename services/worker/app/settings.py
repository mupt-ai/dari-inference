"""Settings for the Temporal worker service."""

from __future__ import annotations

from functools import lru_cache
import logging
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed worker settings loaded from environment variables."""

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
    session_idle_timeout_seconds: int = Field(
        default=1800,
        validation_alias="SESSION_IDLE_TIMEOUT_SECONDS",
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

    @field_validator("session_idle_timeout_seconds")
    @classmethod
    def validate_idle_timeout(cls, value: int) -> int:
        """Require a positive idle timeout."""
        if value <= 0:
            msg = "SESSION_IDLE_TIMEOUT_SECONDS must be positive"
            raise ValueError(msg)
        return value

    @model_validator(mode="after")
    def apply_environment_defaults(self) -> "Settings":
        """Apply defaults derived from the selected environment."""
        if self.temporal_task_queue is None:
            self.temporal_task_queue = f"dari-sessions-{self.app_env}"
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached worker settings object."""
    return Settings()
