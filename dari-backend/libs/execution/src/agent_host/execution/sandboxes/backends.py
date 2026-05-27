"""Provider-neutral session sandbox backend contracts and helpers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from agent_host.domain import ExecutionBackendProvider

from .runtime import RuntimeSandbox


@dataclass(frozen=True, slots=True)
class ResolvedSandboxCredentials:
    """Runtime-only manifest-sandbox credentials resolved from an OrganizationCredential."""

    provider: ExecutionBackendProvider
    api_key: str
    managed: bool = False


@dataclass(frozen=True, slots=True)
class PreparedRuntimeDescriptor:
    """Manifest-backed prepared-runtime descriptor for sandbox provisioning."""

    provider: ExecutionBackendProvider
    template_id: str


@dataclass(frozen=True, slots=True)
class SessionSandboxAcquireResult:
    """Active sandbox plus session-owned durable handle metadata."""

    session_sandbox_id: str
    sandbox: RuntimeSandbox
    provisioned: bool


@dataclass(frozen=True, slots=True)
class SessionSandboxProvisionRequest:
    """Inputs required to provision one provider-native session sandbox."""

    session_id: str
    message_id: str
    attempt: int
    runtime_environment: dict[str, str]
    credentials: ResolvedSandboxCredentials
    prepared_runtime: PreparedRuntimeDescriptor | None
    timeout_seconds: int
    metadata: dict[str, str]
    internet_access: bool = False
    cpu_count: int | None = None
    memory_mb: int | None = None


class SessionSandboxBackend(Protocol):
    """Provision and reconnect provider-native session sandboxes."""

    async def provision_sandbox(
        self,
        request: SessionSandboxProvisionRequest,
    ) -> RuntimeSandbox:
        """Provision one new runtime sandbox."""
        ...

    async def connect_sandbox(
        self,
        *,
        credentials: ResolvedSandboxCredentials,
        provider_handle_json: dict[str, Any],
        timeout_seconds: int,
        runtime_environment: dict[str, str] | None = None,
    ) -> RuntimeSandbox:
        """Reconnect one existing provider sandbox handle."""
        ...

    def build_provider_handle(self, sandbox: RuntimeSandbox) -> dict[str, Any]:
        """Return the provider-native reconnect handle to persist."""
        ...


class SessionSandboxBackendRegistry:
    """Resolve the provider-specific backend for one execution provider."""

    def __init__(self, backends: dict[ExecutionBackendProvider, SessionSandboxBackend]):
        self._backends = dict(backends)

    def get_backend(
        self,
        provider: ExecutionBackendProvider,
    ) -> SessionSandboxBackend:
        backend = self._backends.get(provider)
        if backend is None:
            raise RuntimeError(
                f"Session sandbox provider {provider.value!r} is not supported yet."
            )
        return backend


def build_basic_provider_handle(sandbox: RuntimeSandbox) -> dict[str, Any]:
    return {
        "sandbox_id": sandbox.sandbox_id,
        "backend_name": sandbox.backend_name,
    }


def require_provider_handle_sandbox_id(provider_handle_json: dict[str, Any]) -> str:
    sandbox_id = provider_handle_json.get("sandbox_id")
    if not isinstance(sandbox_id, str) or not sandbox_id.strip():
        raise RuntimeError(
            "Session sandbox provider handle did not contain sandbox_id."
        )
    return sandbox_id
