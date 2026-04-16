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

_SESSION_EXPORTS = {
    "LocalSessionSandboxBackend",
    "PreparedRuntimeDescriptor",
    "SessionSandboxAcquireResult",
    "SessionSandboxBackend",
    "SessionSandboxBackendRegistry",
    "SessionSandboxManager",
    "SessionSandboxProvisionRequest",
}

_E2B_EXPORTS = {
    "E2BRuntimeSandbox": "sandbox",
    "E2BRuntimeSandboxProvider": "sandbox",
    "build_default_e2b_lifecycle": "sandbox",
    "E2BSessionSandboxBackend": "session_backend",
}


def __getattr__(name: str):
    if name in _SESSION_EXPORTS:
        from . import sessions

        return getattr(sessions, name)
    if name in _E2B_EXPORTS:
        from importlib import import_module

        module = import_module(f"..e2b.{_E2B_EXPORTS[name]}", __name__)
        return getattr(module, name)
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
