"""E2B-specific execution backend implementation."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

__all__ = [
    "DefaultExecutionBackendControlPlane",
    "E2BPreparedRuntimeBuilder",
    "E2BRuntimeSandbox",
    "E2BRuntimeSandboxProvider",
    "E2BSessionSandboxBackend",
    "ResolvedE2BExecutionBackendConfig",
    "build_default_e2b_lifecycle",
]

_LAZY_EXPORTS = {
    "DefaultExecutionBackendControlPlane": "control_plane",
    "E2BPreparedRuntimeBuilder": "prepared_runtime",
    "E2BRuntimeSandbox": "sandbox",
    "E2BRuntimeSandboxProvider": "sandbox",
    "E2BSessionSandboxBackend": "session_backend",
    "ResolvedE2BExecutionBackendConfig": "runtime_config",
    "build_default_e2b_lifecycle": "sandbox",
}


def __getattr__(name: str):
    module_name = _LAZY_EXPORTS.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module = import_module(f".{module_name}", __name__)
    return getattr(module, name)


if TYPE_CHECKING:
    from .control_plane import DefaultExecutionBackendControlPlane
    from .prepared_runtime import E2BPreparedRuntimeBuilder
    from .runtime_config import ResolvedE2BExecutionBackendConfig
    from .sandbox import (
        E2BRuntimeSandbox,
        E2BRuntimeSandboxProvider,
        build_default_e2b_lifecycle,
    )
    from .session_backend import E2BSessionSandboxBackend
