"""Runtime-only execution backend config shapes."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ResolvedE2BExecutionBackendConfig:
    """Runtime-only E2B config with decrypted provider auth."""

    api_key: str

    def __post_init__(self) -> None:
        if not self.api_key:
            raise ValueError(
                "Resolved E2B execution backend api_key must be non-empty."
            )


ResolvedExecutionBackendConfig = ResolvedE2BExecutionBackendConfig
