"""Local tempdir-backed session sandbox backend."""

from __future__ import annotations

from typing import Any

from .backends import (
    ResolvedSandboxCredentials,
    SessionSandboxProvisionRequest,
    build_basic_provider_handle,
    require_provider_handle_sandbox_id,
)
from .runtime import LocalRuntimeSandboxProvider, RuntimeSandbox


class LocalSessionSandboxBackend:
    """Local tempdir-backed backend used in tests."""

    def __init__(self) -> None:
        self._provider = LocalRuntimeSandboxProvider()

    async def provision_sandbox(
        self,
        request: SessionSandboxProvisionRequest,
    ) -> RuntimeSandbox:
        return await self._provider.create_sandbox(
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
    ) -> RuntimeSandbox:
        del credentials
        sandbox_id = require_provider_handle_sandbox_id(provider_handle_json)
        return await self._provider.connect_sandbox(
            sandbox_id=sandbox_id,
            timeout_seconds=timeout_seconds,
        )

    def build_provider_handle(self, sandbox: RuntimeSandbox) -> dict[str, Any]:
        return build_basic_provider_handle(sandbox)
