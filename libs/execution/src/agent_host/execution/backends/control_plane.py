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
    OrganizationCredentialNotFoundError,
)
from agent_host.contracts import (
    CreateExecutionBackendRequest,
    E2BExecutionBackendConfig,
)
from agent_host.db import ExecutionBackend
from agent_host.domain import ExecutionBackendProvider, ExecutionBackendStatus

from ..execution_backend_runtime_configs import (
    ResolvedE2BExecutionBackendConfig,
    ResolvedExecutionBackendConfig,
)
from ..organization_credentials import OrganizationCredentialResolver
from ..sandboxes.e2b import E2BRuntimeSandboxProvider
from ..sandboxes.runtime import RuntimeSandboxProvider


class DefaultExecutionBackendControlPlane(ExecutionBackendControlPlane):
    """Validate supported execution backends for the current environment."""

    def __init__(
        self,
        *,
        credential_resolver: OrganizationCredentialResolver,
        e2b_template: str | None,
    ) -> None:
        self._credential_resolver = credential_resolver
        self._e2b_template = e2b_template

    async def validate_create_request(
        self,
        organization_id: str,
        request: CreateExecutionBackendRequest,
    ) -> None:
        if request.provider is not ExecutionBackendProvider.E2B:
            raise ExecutionBackendValidationError(
                f"Execution backend provider {request.provider.value!r} is not supported yet."
            )
        if not isinstance(request.config, E2BExecutionBackendConfig):
            raise ExecutionBackendValidationError(
                "Execution backend config must match the selected provider."
            )

        try:
            credential = await self._credential_resolver.resolve_one(
                organization_id,
                request.config.api_key_credential_name,
                touch_last_used=False,
            )
        except (OrganizationCredentialNotFoundError, ValueError) as exc:
            raise ExecutionBackendValidationError(str(exc)) from exc
        except Exception as exc:
            raise ExecutionBackendPlatformError(
                "Failed to resolve the referenced organization credential."
            ) from exc

        try:
            await asyncio.to_thread(_validate_e2b_api_key, credential.value)
        except Exception as exc:
            raise _classify_e2b_validation_exception(exc) from exc

    def validate_publish_selection(
        self,
        *,
        provider: ExecutionBackendProvider,
    ) -> None:
        if provider is not ExecutionBackendProvider.E2B:
            raise ExecutionBackendValidationError(
                f"Execution backend provider {provider.value!r} is not supported yet."
            )


@dataclass(frozen=True, slots=True)
class ResolvedExecutionBackend:
    """Decrypted execution backend config for runtime use."""

    id: str
    provider: ExecutionBackendProvider
    config: ResolvedExecutionBackendConfig


@dataclass(frozen=True, slots=True)
class _LegacyInlineE2BExecutionBackendConfig:
    """Backward-compatible shape for older stored execution backend rows."""

    api_key: str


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
) -> E2BExecutionBackendConfig | _LegacyInlineE2BExecutionBackendConfig:
    if provider is ExecutionBackendProvider.E2B:
        legacy_api_key = value.get("api_key")
        if isinstance(legacy_api_key, str) and legacy_api_key.strip():
            return _LegacyInlineE2BExecutionBackendConfig(api_key=legacy_api_key)
        return E2BExecutionBackendConfig.from_stored_object(value)
    raise RuntimeError(
        f"Execution backend provider {provider.value!r} is not supported yet."
    )


async def _resolve_runtime_execution_backend_config(
    *,
    organization_id: str,
    provider: ExecutionBackendProvider,
    config: E2BExecutionBackendConfig | _LegacyInlineE2BExecutionBackendConfig,
    credential_resolver: OrganizationCredentialResolver,
) -> ResolvedExecutionBackendConfig:
    if provider is ExecutionBackendProvider.E2B:
        if isinstance(config, _LegacyInlineE2BExecutionBackendConfig):
            return ResolvedE2BExecutionBackendConfig(api_key=config.api_key)
        credential = await credential_resolver.resolve_one(
            organization_id,
            config.api_key_credential_name,
            touch_last_used=True,
        )
        return ResolvedE2BExecutionBackendConfig(api_key=credential.value)
    raise RuntimeError(
        f"Execution backend provider {provider.value!r} is not supported yet."
    )


def _classify_e2b_validation_exception(exc: Exception) -> Exception:
    status_code = _extract_status_code(exc)
    try:
        from e2b.exceptions import (
            AuthenticationException,
            RateLimitException,
            TimeoutException,
        )
    except Exception:  # pragma: no cover - import failure is not expected in prod
        AuthenticationException = RateLimitException = TimeoutException = ()  # type: ignore[assignment]

    if isinstance(exc, AuthenticationException) or status_code in {401, 403}:
        return ExecutionBackendValidationError(
            "E2B rejected the referenced credential."
        )
    if (
        isinstance(exc, (RateLimitException, TimeoutException))
        or status_code == 429
        or (status_code is not None and status_code >= 500)
    ):
        return ExecutionBackendPlatformError(
            "E2B is unavailable while validating this credential."
        )
    return ExecutionBackendPlatformError(
        "Failed to validate the referenced E2B credential."
    )


def _validate_e2b_api_key(api_key: str) -> None:
    from e2b import Sandbox

    Sandbox.list(limit=1, api_key=api_key).next_items()


def _extract_status_code(exc: Exception) -> int | None:
    status_code = getattr(exc, "status_code", None)
    if isinstance(status_code, int):
        return status_code

    response = getattr(exc, "response", None)
    if response is None:
        return None

    response_status_code = getattr(response, "status_code", None)
    if isinstance(response_status_code, int):
        return response_status_code
    return None
