"""HTTP transport schemas for session resources."""

from __future__ import annotations

from datetime import datetime
import re

from pydantic import BaseModel, ConfigDict, Field, field_validator

from agent_host.contracts.environment_variables import (
    normalize_environment_variable_name,
)
from agent_host.domain import MessageStatus, SessionStatus

from .session_metadata import validate_session_metadata

SESSION_LLM_API_KEY_OVERRIDE_SECRET_NAME = "_DARI_SESSION_LLM_API_KEY"
_LLM_ID_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+$")


class CreateSessionPayload(BaseModel):
    """Optional session creation payload."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    storage_binding_id: str | None = None
    version_id: str | None = None
    secrets: dict[str, str] | None = None
    llm_id: str | None = None
    llm_api_key: str | None = None
    internet_access: bool | None = None
    metadata: dict[str, str] | None = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str | None) -> str | None:
        """Validate optional user-visible session name."""
        if value is None:
            return None
        normalized = value.strip()
        if normalized == "":
            raise ValueError("Session name must be a non-empty string when provided.")
        return normalized

    @field_validator("secrets")
    @classmethod
    def validate_secrets(cls, value: dict[str, str] | None) -> dict[str, str] | None:
        """Validate runtime secret names and values."""
        if value is None:
            return None

        normalized: dict[str, str] = {}
        for raw_name, secret_value in value.items():
            name = normalize_environment_variable_name(
                raw_name,
                non_string_error="Session secret names must match ^[A-Z_][A-Z0-9_]*$.",
                empty_error="Session secret names must be non-empty.",
                invalid_error="Session secret names must match ^[A-Z_][A-Z0-9_]*$.",
            )
            if name == SESSION_LLM_API_KEY_OVERRIDE_SECRET_NAME:
                raise ValueError(f"Session secret name {name!r} is reserved.")
            if not isinstance(secret_value, str) or secret_value == "":
                raise ValueError("Session secret values must be non-empty strings.")
            if name in normalized:
                raise ValueError(f"Duplicate session secret name {name!r}.")
            normalized[name] = secret_value
        return normalized

    @field_validator("metadata")
    @classmethod
    def validate_metadata(cls, value: dict[str, str] | None) -> dict[str, str]:
        """Validate optional caller-defined session metadata."""
        return validate_session_metadata(value)

    @field_validator("llm_id")
    @classmethod
    def validate_llm_id(cls, value: str | None) -> str | None:
        """Validate optional manifest LLM selection."""
        if value is None:
            return None
        normalized = value.strip()
        if normalized == "":
            raise ValueError("Session llm_id must be a non-empty string when provided.")
        if not _LLM_ID_PATTERN.fullmatch(normalized):
            raise ValueError(
                "Session llm_id must contain only letters, numbers, '.', '_', or '-'."
            )
        return normalized

    @field_validator("llm_api_key")
    @classmethod
    def validate_llm_api_key(cls, value: str | None) -> str | None:
        """Validate the optional runtime LLM API key override."""
        if value is None:
            return None
        if not isinstance(value, str) or value == "":
            raise ValueError("Session LLM API key must be a non-empty string.")
        return value


class SessionResponseBody(BaseModel):
    """Documented session response payload."""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str | None = None
    agent_id: str
    version_id: str
    storage_binding_id: str | None = None
    llm_id: str | None = None
    internet_access: bool
    status: SessionStatus
    last_message_id: str | None = None
    last_message_status: MessageStatus | None = None
    created_at: datetime
    metadata: dict[str, str] = Field(default_factory=dict)


class SessionsResponseBody(BaseModel):
    """List sessions response payload."""

    model_config = ConfigDict(extra="forbid")

    sessions: list[SessionResponseBody]
