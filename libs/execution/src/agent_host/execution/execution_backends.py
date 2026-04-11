"""Execution backend validation and runtime resolution helpers."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_host.application import (
    CredentialCipher,
    ExecutionBackendControlPlane,
    ExecutionBackendPlatformError,
    ExecutionBackendValidationError,
)
from agent_host.contracts import (
    CreateExecutionBackendRequest,
    E2BExecutionBackendConfig,
    ExecutionBackendConfig,
)
from agent_host.db import ExecutionBackend
from agent_host.domain import ExecutionBackendProvider, ExecutionBackendStatus

from .sandboxes import E2BRuntimeSandboxProvider, RuntimeSandboxProvider


class DefaultExecutionBackendControlPlane(ExecutionBackendControlPlane):
    """Validate supported execution backends for the current environment."""

    def __init__(self, *, e2b_template: str | None) -> None:
        self._e2b_template = e2b_template

    async def validate_create_request(
        self,
        request: CreateExecutionBackendRequest,
    ) -> None:
        if request.provider is not ExecutionBackendProvider.E2B:
            raise ExecutionBackendValidationError(
                f"Execution backend provider {request.provider.value!r} is not supported yet."
            )
        if self._e2b_template is None:
            raise ExecutionBackendPlatformError(
                "E2B execution backends are not configured in this environment."
            )
        if not isinstance(request.config, E2BExecutionBackendConfig):
            raise ExecutionBackendValidationError(
                "Execution backend config must match the selected provider."
            )

        from e2b import Sandbox

        try:
            await asyncio.to_thread(
                Sandbox.list,
                limit=1,
                api_key=request.config.api_key,
            )
        except Exception as exc:
            raise ExecutionBackendValidationError(
                "Failed to validate the provided E2B API key."
            ) from exc

    def validate_publish_selection(
        self,
        *,
        provider: ExecutionBackendProvider,
    ) -> None:
        if provider is not ExecutionBackendProvider.E2B:
            raise ExecutionBackendValidationError(
                f"Execution backend provider {provider.value!r} is not supported yet."
            )
        if self._e2b_template is None:
            raise ExecutionBackendPlatformError(
                "E2B execution backends are not configured in this environment."
            )


@dataclass(frozen=True, slots=True)
class ResolvedExecutionBackend:
    """Decrypted execution backend config for runtime use."""

    id: str
    provider: ExecutionBackendProvider
    config: ExecutionBackendConfig


class ExecutionBackendResolver:
    """Resolve encrypted execution backends into provider config."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        cipher: CredentialCipher,
    ) -> None:
        self._session_factory = session_factory
        self._cipher = cipher

    async def resolve_backend(
        self,
        execution_backend_id: str,
    ) -> ResolvedExecutionBackend:
        """Decrypt one stored execution backend, including soft-deleted rows."""
        async with self._session_factory() as session:
            record = await session.get(ExecutionBackend, execution_backend_id)
            if record is None:
                raise RuntimeError(
                    f"Unknown execution backend {execution_backend_id!r}."
                )
            if record.status is not ExecutionBackendStatus.READY:
                raise RuntimeError(
                    f"Execution backend {execution_backend_id!r} is not ready."
                )

            plaintext = await self._cipher.decrypt(
                record.ciphertext,
                key_name=record.kms_key_name,
            )
            try:
                config_json = json.loads(plaintext)
            except json.JSONDecodeError as exc:
                raise RuntimeError(
                    f"Execution backend {execution_backend_id!r} stored invalid config."
                ) from exc
            if not isinstance(config_json, dict):
                raise RuntimeError(
                    f"Execution backend {execution_backend_id!r} stored non-object config."
                )

            record.last_used_at = datetime.now(tz=UTC)
            await session.commit()
            provider = record.provider
            backend_id = record.id

        return ResolvedExecutionBackend(
            id=backend_id,
            provider=provider,
            config=_load_execution_backend_config(provider, config_json),
        )


class ExecutionBackendSandboxProviderFactory:
    """Instantiate runtime sandbox providers from resolved backend config."""

    def __init__(
        self,
        *,
        backend_resolver: ExecutionBackendResolver,
        e2b_template: str | None,
    ) -> None:
        self._backend_resolver = backend_resolver
        self._e2b_template = e2b_template

    async def get_provider(self, execution_backend_id: str) -> RuntimeSandboxProvider:
        """Build a provider for one pinned execution backend."""
        backend = await self._backend_resolver.resolve_backend(execution_backend_id)
        if backend.provider is ExecutionBackendProvider.E2B:
            if self._e2b_template is None:
                raise RuntimeError(
                    "E2B execution backends are not configured in this environment."
                )
            assert isinstance(backend.config, E2BExecutionBackendConfig)
            return E2BRuntimeSandboxProvider(
                template=self._e2b_template,
                api_key=backend.config.api_key,
            )
        raise RuntimeError(
            f"Execution backend provider {backend.provider.value!r} is not supported yet."
        )


def _load_execution_backend_config(
    provider: ExecutionBackendProvider,
    value: dict[str, object],
) -> ExecutionBackendConfig:
    if provider is ExecutionBackendProvider.E2B:
        return E2BExecutionBackendConfig.from_stored_object(value)
    raise RuntimeError(
        f"Execution backend provider {provider.value!r} is not supported yet."
    )
