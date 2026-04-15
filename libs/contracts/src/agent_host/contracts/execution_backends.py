"""Contracts for organization execution backend management."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping

from agent_host.domain import ExecutionBackendProvider, ExecutionBackendStatus

from .environment_variables import (
    normalize_environment_variable_name as _normalize_environment_variable_name,
)


@dataclass(frozen=True, slots=True)
class E2BExecutionBackendConfig:
    """Provider-specific config for E2B-backed sandbox execution."""

    api_key_credential_name: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "api_key_credential_name",
            _normalize_environment_variable_name(
                self.api_key_credential_name,
                non_string_error=(
                    "Execution backend api_key_credential_name must match "
                    "^[A-Z_][A-Z0-9_]*$."
                ),
                empty_error=(
                    "Execution backend api_key_credential_name must be non-empty."
                ),
                invalid_error=(
                    "Execution backend api_key_credential_name must match "
                    "^[A-Z_][A-Z0-9_]*$."
                ),
            ),
        )

    def to_stored_object(self) -> dict[str, str]:
        """Serialize the config for encrypted durable storage."""
        return {"api_key_credential_name": self.api_key_credential_name}

    @classmethod
    def from_stored_object(
        cls,
        value: Mapping[str, Any],
    ) -> "E2BExecutionBackendConfig":
        """Parse stored provider config after decryption."""
        if "api_key" in value:
            raise ValueError(
                "Execution backend inline config.api_key is no longer supported; "
                "use config.api_key_credential_name."
            )

        unsupported = sorted(
            key for key in value if key not in {"api_key_credential_name"}
        )
        if unsupported:
            quoted = ", ".join(repr(key) for key in unsupported)
            raise ValueError(
                f"Execution backend config contains unsupported fields: {quoted}."
            )

        api_key_credential_name = value.get("api_key_credential_name")
        if not isinstance(api_key_credential_name, str):
            raise ValueError(
                "Execution backend config is missing string api_key_credential_name."
            )
        return cls(api_key_credential_name=api_key_credential_name)


ExecutionBackendConfig = E2BExecutionBackendConfig


@dataclass(frozen=True, slots=True)
class CreateExecutionBackendRequest:
    """Create one immutable organization execution backend."""

    name: str
    provider: ExecutionBackendProvider
    config: ExecutionBackendConfig

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("Execution backend name must be non-empty.")
        if self.provider is ExecutionBackendProvider.E2B and not isinstance(
            self.config, E2BExecutionBackendConfig
        ):
            raise TypeError(
                "Execution backend config must match the selected provider."
            )
        if self.provider is not ExecutionBackendProvider.E2B:
            raise ValueError(
                f"Execution backend provider {self.provider.value!r} is not supported yet."
            )


@dataclass(frozen=True, slots=True)
class ExecutionBackendSummary:
    """Non-secret execution backend metadata."""

    id: str
    name: str
    provider: ExecutionBackendProvider
    status: ExecutionBackendStatus
    status_reason: str | None
    created_by_user_id: str
    updated_by_user_id: str
    created_at: datetime
    updated_at: datetime
    last_validated_at: datetime | None
    last_used_at: datetime | None
    deleted_at: datetime | None
