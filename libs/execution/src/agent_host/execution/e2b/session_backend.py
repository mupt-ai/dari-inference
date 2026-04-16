"""E2B-backed session sandbox backend."""

from __future__ import annotations

from typing import Any

from agent_host.domain import ExecutionBackendProvider

from ..backends.control_plane import ResolvedExecutionBackend
from ..runtime.prepared import resolve_prepared_runtime_launch_ref
from ..sandboxes.runtime import RuntimeSandbox
from ..sandboxes.sessions import (
    PreparedRuntimeDescriptor,
    SessionSandboxProvisionRequest,
)
from .runtime_config import ResolvedE2BExecutionBackendConfig
from .sandbox import E2BRuntimeSandboxProvider


class E2BSessionSandboxBackend:
    """E2B-backed session sandbox backend using prepared templates when present."""

    def __init__(self, *, fallback_template: str | None = None) -> None:
        self._fallback_template = fallback_template

    async def provision_sandbox(
        self,
        request: SessionSandboxProvisionRequest,
    ) -> RuntimeSandbox:
        if request.execution_backend.provider is not ExecutionBackendProvider.E2B:
            raise RuntimeError(
                f"Unsupported execution backend provider {request.execution_backend.provider.value!r}."
            )
        if not isinstance(
            request.execution_backend.config,
            ResolvedE2BExecutionBackendConfig,
        ):
            raise RuntimeError(
                "Resolved execution backend config did not match provider 'e2b'."
            )

        template = _resolve_e2b_launch_ref(
            prepared_runtime=request.prepared_runtime,
            fallback_template=self._fallback_template,
        )
        provider = E2BRuntimeSandboxProvider(
            template=template,
            api_key=request.execution_backend.config.api_key,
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
        execution_backend: ResolvedExecutionBackend,
        provider_handle_json: dict[str, Any],
        timeout_seconds: int,
    ) -> RuntimeSandbox:
        if execution_backend.provider is not ExecutionBackendProvider.E2B:
            raise RuntimeError(
                f"Unsupported execution backend provider {execution_backend.provider.value!r}."
            )
        if not isinstance(
            execution_backend.config,
            ResolvedE2BExecutionBackendConfig,
        ):
            raise RuntimeError(
                "Resolved execution backend config did not match provider 'e2b'."
            )

        sandbox_id = _require_provider_handle_sandbox_id(provider_handle_json)
        provider = E2BRuntimeSandboxProvider(
            api_key=execution_backend.config.api_key,
        )
        return await provider.connect_sandbox(
            sandbox_id=sandbox_id,
            timeout_seconds=timeout_seconds,
        )

    def build_provider_handle(self, sandbox: RuntimeSandbox) -> dict[str, Any]:
        return {
            "sandbox_id": sandbox.sandbox_id,
            "backend_name": sandbox.backend_name,
        }


def _resolve_e2b_launch_ref(
    *,
    prepared_runtime: PreparedRuntimeDescriptor | None,
    fallback_template: str | None,
) -> str | None:
    if prepared_runtime is not None:
        if prepared_runtime.execution_backend_id is None:
            if prepared_runtime.template_id is None:
                raise RuntimeError(
                    "Manifest sandbox prepared runtime metadata did not contain template_id."
                )
            return prepared_runtime.template_id
        if prepared_runtime.prepared_ref is None:
            raise RuntimeError(
                "Prepared runtime descriptor did not contain prepared_ref."
            )
        return resolve_prepared_runtime_launch_ref(
            provider=prepared_runtime.provider,
            prepared_ref=prepared_runtime.prepared_ref,
            metadata_json=prepared_runtime.metadata_json,
        )
    return fallback_template


def _require_provider_handle_sandbox_id(provider_handle_json: dict[str, Any]) -> str:
    sandbox_id = provider_handle_json.get("sandbox_id")
    if not isinstance(sandbox_id, str) or not sandbox_id.strip():
        raise RuntimeError(
            "Session sandbox provider handle did not contain sandbox_id."
        )
    return sandbox_id
