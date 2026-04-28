"""E2B-specific execution backend implementation."""

from __future__ import annotations

from typing import Any

from .pricing import (
    DEFAULT_E2B_PRICING,
    E2BPricing,
    E2BSandboxCostBreakdown,
    compute_e2b_sandbox_cost,
)

__all__ = [
    "DEFAULT_E2B_PRICING",
    "E2BPricing",
    "E2BPreparedRuntimeBuilder",
    "E2BRuntimeSandbox",
    "E2BRuntimeSandboxProvider",
    "E2BSandboxCostBreakdown",
    "E2BSessionSandboxBackend",
    "ResolvedE2BExecutionBackendConfig",
    "build_default_e2b_lifecycle",
    "compute_e2b_sandbox_cost",
]


def __getattr__(name: str) -> Any:
    if name == "E2BPreparedRuntimeBuilder":
        from .prepared_runtime import E2BPreparedRuntimeBuilder

        return E2BPreparedRuntimeBuilder
    if name == "ResolvedE2BExecutionBackendConfig":
        from .runtime_config import ResolvedE2BExecutionBackendConfig

        return ResolvedE2BExecutionBackendConfig
    if name in {
        "E2BRuntimeSandbox",
        "E2BRuntimeSandboxProvider",
        "build_default_e2b_lifecycle",
    }:
        from .sandbox import (
            E2BRuntimeSandbox,
            E2BRuntimeSandboxProvider,
            build_default_e2b_lifecycle,
        )

        return {
            "E2BRuntimeSandbox": E2BRuntimeSandbox,
            "E2BRuntimeSandboxProvider": E2BRuntimeSandboxProvider,
            "build_default_e2b_lifecycle": build_default_e2b_lifecycle,
        }[name]
    if name == "E2BSessionSandboxBackend":
        from .session_backend import E2BSessionSandboxBackend

        return E2BSessionSandboxBackend
    raise AttributeError(name)
