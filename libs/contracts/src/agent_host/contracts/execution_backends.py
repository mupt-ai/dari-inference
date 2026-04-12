"""Contracts for organization execution backend management."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping

from agent_host.domain import ExecutionBackendProvider, ExecutionBackendStatus


@dataclass(frozen=True, slots=True)
class E2BExecutionBackendConfig:
    """Provider-specific config for E2B-backed sandbox execution."""

    api_key: str

    def __post_init__(self) -> None:
        if not self.api_key.strip():
            raise ValueError("Execution backend api_key must be non-empty.")

    def to_stored_object(self) -> dict[str, str]:
        """Serialize the config for encrypted durable storage."""
        return {"api_key": self.api_key}

    @classmethod
    def from_stored_object(
        cls,
        value: Mapping[str, Any],
    ) -> "E2BExecutionBackendConfig":
        """Parse stored provider config after decryption."""
        api_key = value.get("api_key")
        if not isinstance(api_key, str):
            raise ValueError("Execution backend config is missing string api_key.")
        return cls(api_key=api_key)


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
