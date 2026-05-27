"""E2B-backed session sandbox backend."""

from __future__ import annotations

from typing import Any

from agent_host.domain import ExecutionBackendProvider

from ..backends import (
    PreparedRuntimeDescriptor,
    ResolvedSandboxCredentials,
    SessionSandboxProvisionRequest,
    build_basic_provider_handle,
    require_provider_handle_sandbox_id,
)
from ..runtime import RuntimeSandbox
from .sandbox import E2BRuntimeSandboxProvider


class E2BSessionSandboxBackend:
    """E2B-backed session sandbox backend using manifest-built templates."""

    async def provision_sandbox(
        self,
        request: SessionSandboxProvisionRequest,
    ) -> RuntimeSandbox:
        _require_e2b_credentials(request.credentials)
        template = _resolve_e2b_launch_ref(
            prepared_runtime=request.prepared_runtime,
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
            internet_access=request.internet_access,
        )

    async def connect_sandbox(
        self,
        *,
        credentials: ResolvedSandboxCredentials,
        provider_handle_json: dict[str, Any],
        timeout_seconds: int,
        runtime_environment: dict[str, str] | None = None,
    ) -> RuntimeSandbox:
        del runtime_environment
        _require_e2b_credentials(credentials)
        sandbox_id = require_provider_handle_sandbox_id(provider_handle_json)
        provider = E2BRuntimeSandboxProvider(api_key=credentials.api_key)
        return await provider.connect_sandbox(
            sandbox_id=sandbox_id,
            timeout_seconds=timeout_seconds,
        )

    def build_provider_handle(self, sandbox: RuntimeSandbox) -> dict[str, Any]:
        return build_basic_provider_handle(sandbox)


def _require_e2b_credentials(credentials: ResolvedSandboxCredentials) -> None:
    if credentials.provider is not ExecutionBackendProvider.E2B:
        raise RuntimeError(
            f"Unsupported sandbox provider {credentials.provider.value!r}."
        )


def _resolve_e2b_launch_ref(
    *,
    prepared_runtime: PreparedRuntimeDescriptor | None,
) -> str:
    if prepared_runtime is None:
        raise RuntimeError(
            "E2B session sandbox provisioning requires a prepared runtime template."
        )
    return prepared_runtime.template_id
