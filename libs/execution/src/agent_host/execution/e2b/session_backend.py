"""E2B-backed session sandbox backend."""

from __future__ import annotations

from typing import Any

from agent_host.domain import ExecutionBackendProvider

from ..sandboxes.runtime import RuntimeSandbox
from ..sandboxes.sessions import (
    PreparedRuntimeDescriptor,
    ResolvedSandboxCredentials,
    SessionSandboxProvisionRequest,
)
from .sandbox import E2BRuntimeSandboxProvider


class E2BSessionSandboxBackend:
    """E2B-backed session sandbox backend using manifest-built templates."""

    def __init__(self, *, fallback_template: str | None = None) -> None:
        self._fallback_template = fallback_template

    async def provision_sandbox(
        self,
        request: SessionSandboxProvisionRequest,
    ) -> RuntimeSandbox:
        _require_e2b_credentials(request.credentials)
        template = _resolve_e2b_launch_ref(
            prepared_runtime=request.prepared_runtime,
            fallback_template=self._fallback_template,
        )
        provider = E2BRuntimeSandboxProvider(
            template=template,
            api_key=request.credentials.api_key,
        )
        return await provider.create_sandbox(
            session_id=request.session_id,
            message_id=request.message_id,
            attempt=request.attempt,
            envs=request.runtime_environment,
            metadata=request.metadata,
            timeout_seconds=request.timeout_seconds,
        )

    async def connect_sandbox(
        self,
        *,
        credentials: ResolvedSandboxCredentials,
        provider_handle_json: dict[str, Any],
        timeout_seconds: int,
    ) -> RuntimeSandbox:
        _require_e2b_credentials(credentials)
        sandbox_id = _require_provider_handle_sandbox_id(provider_handle_json)
        provider = E2BRuntimeSandboxProvider(api_key=credentials.api_key)
        return await provider.connect_sandbox(
            sandbox_id=sandbox_id,
            timeout_seconds=timeout_seconds,
        )

    def build_provider_handle(self, sandbox: RuntimeSandbox) -> dict[str, Any]:
        return {
            "sandbox_id": sandbox.sandbox_id,
            "backend_name": sandbox.backend_name,
        }


def _require_e2b_credentials(credentials: ResolvedSandboxCredentials) -> None:
    if credentials.provider is not ExecutionBackendProvider.E2B:
        raise RuntimeError(
            f"Unsupported sandbox provider {credentials.provider.value!r}."
        )


def _resolve_e2b_launch_ref(
    *,
    prepared_runtime: PreparedRuntimeDescriptor | None,
    fallback_template: str | None,
) -> str | None:
    if prepared_runtime is None:
        return fallback_template
    return prepared_runtime.template_id


def _require_provider_handle_sandbox_id(provider_handle_json: dict[str, Any]) -> str:
    sandbox_id = provider_handle_json.get("sandbox_id")
    if not isinstance(sandbox_id, str) or not sandbox_id.strip():
        raise RuntimeError(
            "Session sandbox provider handle did not contain sandbox_id."
        )
    return sandbox_id
