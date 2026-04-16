"""Execution backend resolver and provider-factory helpers."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_host.application import (
    CredentialCipher,
    OrganizationCredentialNotFoundError,
)
from agent_host.contracts import E2BExecutionBackendConfig
from agent_host.db import ExecutionBackend
from agent_host.domain import ExecutionBackendProvider, ExecutionBackendStatus

from ..e2b.runtime_config import ResolvedE2BExecutionBackendConfig
from ..e2b.sandbox import E2BRuntimeSandboxProvider
from ..execution_backend_runtime_configs import ResolvedExecutionBackendConfig
from ..organization_credentials import OrganizationCredentialResolver
from ..sandboxes.runtime import RuntimeSandboxProvider


@dataclass(frozen=True, slots=True)
class ResolvedExecutionBackend:
    """Decrypted execution backend config for runtime use."""

    id: str
    provider: ExecutionBackendProvider
    config: ResolvedExecutionBackendConfig


class ExecutionBackendResolver:
    """Resolve encrypted execution backends into provider config."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        cipher: CredentialCipher,
        credential_resolver: OrganizationCredentialResolver,
    ) -> None:
        self._session_factory = session_factory
        self._cipher = cipher
        self._credential_resolver = credential_resolver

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

            try:
                stored_config = _load_execution_backend_config(
                    record.provider,
                    config_json,
                )
            except ValueError as exc:
                raise RuntimeError(
                    f"Execution backend {execution_backend_id!r} cannot be resolved: {exc}"
                ) from exc

            try:
                resolved_config = await _resolve_runtime_execution_backend_config(
                    organization_id=record.organization_id,
                    provider=record.provider,
                    config=stored_config,
                    credential_resolver=self._credential_resolver,
                )
            except (OrganizationCredentialNotFoundError, ValueError) as exc:
                raise RuntimeError(
                    f"Execution backend {execution_backend_id!r} cannot be resolved: {exc}"
                ) from exc

            record.last_used_at = datetime.now(tz=UTC)
            await session.commit()
            return ResolvedExecutionBackend(
                id=record.id,
                provider=record.provider,
                config=resolved_config,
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
            assert isinstance(backend.config, ResolvedE2BExecutionBackendConfig)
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
) -> E2BExecutionBackendConfig:
    if provider is ExecutionBackendProvider.E2B:
        return E2BExecutionBackendConfig.from_stored_object(value)
    raise RuntimeError(
        f"Execution backend provider {provider.value!r} is not supported yet."
    )


async def _resolve_runtime_execution_backend_config(
    *,
    organization_id: str,
    provider: ExecutionBackendProvider,
    config: E2BExecutionBackendConfig,
    credential_resolver: OrganizationCredentialResolver,
) -> ResolvedExecutionBackendConfig:
    if provider is ExecutionBackendProvider.E2B:
        credential = await credential_resolver.resolve_one(
            organization_id,
            config.api_key_credential_name,
            touch_last_used=True,
        )
        return ResolvedE2BExecutionBackendConfig(api_key=credential.value)
    raise RuntimeError(
        f"Execution backend provider {provider.value!r} is not supported yet."
    )
