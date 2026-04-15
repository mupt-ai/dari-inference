"""Runtime and session sandbox helpers."""

from .runtime import (
    BUNDLE_ROOT,
    WORKSPACE_ROOT,
    LocalRuntimeSandbox,
    LocalRuntimeSandboxProvider,
    RuntimeSandbox,
    RuntimeSandboxProvider,
    SandboxCommandResult,
)
from .e2b import (
    E2BRuntimeSandbox,
    E2BRuntimeSandboxProvider,
    build_default_e2b_lifecycle,
)

_SESSION_EXPORTS = {
    "E2BSessionSandboxBackend",
    "LocalSessionSandboxBackend",
    "PreparedRuntimeDescriptor",
    "SessionSandboxAcquireResult",
    "SessionSandboxBackend",
    "SessionSandboxBackendRegistry",
    "SessionSandboxManager",
    "SessionSandboxProvisionRequest",
}


def __getattr__(name: str):
    if name in _SESSION_EXPORTS:
        from . import sessions

        return getattr(sessions, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "BUNDLE_ROOT",
    "WORKSPACE_ROOT",
    "E2BRuntimeSandbox",
    "E2BRuntimeSandboxProvider",
    "E2BSessionSandboxBackend",
    "LocalRuntimeSandbox",
    "LocalRuntimeSandboxProvider",
    "LocalSessionSandboxBackend",
    "PreparedRuntimeDescriptor",
    "RuntimeSandbox",
    "RuntimeSandboxProvider",
    "SandboxCommandResult",
    "SessionSandboxAcquireResult",
    "SessionSandboxBackend",
    "SessionSandboxBackendRegistry",
    "SessionSandboxManager",
    "SessionSandboxProvisionRequest",
    "build_default_e2b_lifecycle",
]
