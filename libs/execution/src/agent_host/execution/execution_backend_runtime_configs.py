"""Runtime-only execution backend config shapes."""

from __future__ import annotations

from .e2b.runtime_config import ResolvedE2BExecutionBackendConfig

ResolvedExecutionBackendConfig = ResolvedE2BExecutionBackendConfig

__all__ = [
    "ResolvedE2BExecutionBackendConfig",
    "ResolvedExecutionBackendConfig",
]
