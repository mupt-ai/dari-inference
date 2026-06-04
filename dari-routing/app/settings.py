"""Application settings for the Dari routing service."""

from __future__ import annotations

from functools import lru_cache
from typing import Annotated, Literal

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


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
    pi_ai_import: str = Field(
        default="@earendil-works/pi-ai",
        validation_alias="DARI_PI_AI_IMPORT",
    )
    pi_runner_timeout_seconds: int = Field(
        default=1800,
        gt=0,
        validation_alias="DARI_PI_RUNNER_TIMEOUT_SECONDS",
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
