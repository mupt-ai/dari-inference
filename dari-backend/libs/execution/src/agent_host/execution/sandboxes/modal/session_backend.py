"""Modal-backed session sandbox backend."""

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
from .sandbox import ModalRuntimeSandbox, ModalRuntimeSandboxProvider

_SNAPSHOT_IMAGE_ID_KEY = "snapshot_image_id"
_INTERNET_ACCESS_KEY = "internet_access"
_CPU_COUNT_KEY = "cpu_count"
_MEMORY_MB_KEY = "memory_mb"


class ModalSessionSandboxBackend:
    """Modal-backed session sandbox backend using manifest-built images."""

    async def provision_sandbox(
        self,
        request: SessionSandboxProvisionRequest,
    ) -> RuntimeSandbox:
        _require_modal_credentials(request.credentials)
        image_id = _resolve_modal_image_id(prepared_runtime=request.prepared_runtime)
        provider = ModalRuntimeSandboxProvider(
            image_id=image_id,
            api_key=request.credentials.api_key,
            cpu_count=request.cpu_count,
            memory_mb=request.memory_mb,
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
        _require_modal_credentials(credentials)
        snapshot_image_id = provider_handle_json.get(_SNAPSHOT_IMAGE_ID_KEY)
        internet_access = bool(provider_handle_json.get(_INTERNET_ACCESS_KEY))
        provider = ModalRuntimeSandboxProvider(
            api_key=credentials.api_key,
            cpu_count=_optional_positive_int(provider_handle_json.get(_CPU_COUNT_KEY)),
            memory_mb=_optional_positive_int(provider_handle_json.get(_MEMORY_MB_KEY)),
        )
        if isinstance(snapshot_image_id, str) and snapshot_image_id.strip():
            if runtime_environment is None:
                raise RuntimeError(
                    "Modal snapshot resume requires runtime_environment."
                )
            return await provider.create_sandbox_from_image(
                image_id=snapshot_image_id.strip(),
                envs=dict(runtime_environment),
                tags={"resumed_from_snapshot": "true"},
                timeout_seconds=timeout_seconds,
                internet_access=internet_access,
            )
        sandbox_id = require_provider_handle_sandbox_id(provider_handle_json)
        return await provider.connect_sandbox(
            sandbox_id=sandbox_id,
            timeout_seconds=timeout_seconds,
            internet_access=internet_access,
        )

    def build_provider_handle(self, sandbox: RuntimeSandbox) -> dict[str, Any]:
        handle = build_basic_provider_handle(sandbox)
        if isinstance(sandbox, ModalRuntimeSandbox):
            handle[_INTERNET_ACCESS_KEY] = sandbox.internet_access
            if sandbox.cpu_count is not None:
                handle[_CPU_COUNT_KEY] = sandbox.cpu_count
            if sandbox.memory_mb is not None:
                handle[_MEMORY_MB_KEY] = sandbox.memory_mb
            snapshot_image_id = sandbox.snapshot_image_id
            if snapshot_image_id is not None:
                handle[_SNAPSHOT_IMAGE_ID_KEY] = snapshot_image_id
        return handle


def _require_modal_credentials(credentials: ResolvedSandboxCredentials) -> None:
    if credentials.provider is not ExecutionBackendProvider.MODAL:
        raise RuntimeError(
            f"Unsupported sandbox provider {credentials.provider.value!r}."
        )


def _optional_positive_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and value > 0:
        return value
    return None


def _resolve_modal_image_id(
    *,
    prepared_runtime: PreparedRuntimeDescriptor | None,
) -> str:
    if prepared_runtime is None:
        raise RuntimeError(
            "Modal session sandbox provisioning requires a prepared runtime image."
        )
    if prepared_runtime.provider is not ExecutionBackendProvider.MODAL:
        raise RuntimeError(
            f"Prepared runtime provider {prepared_runtime.provider.value!r} cannot launch a Modal sandbox."
        )
    return prepared_runtime.template_id
