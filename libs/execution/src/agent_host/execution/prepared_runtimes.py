"""Provider-prepared runtime helpers for published versions."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from http import HTTPStatus
import json
import re
from typing import TYPE_CHECKING, Any, Protocol

from agent_host.domain import ExecutionBackendProvider

if TYPE_CHECKING:
    from .execution_backends import ExecutionBackendResolver

from .execution_backend_runtime_configs import ResolvedE2BExecutionBackendConfig

_PREPARED_REF_SANITIZER = re.compile(r"[^a-z0-9-]+")


@dataclass(frozen=True, slots=True)
class PreparedRuntimeBuildRequest:
    """Inputs required to prepare one provider runtime from a built image."""

    version_id: str
    execution_backend_id: str
    runtime_image_ref: str


@dataclass(frozen=True, slots=True)
class PreparedRuntimeBuildResult:
    """Resolved provider-specific runtime ref for one version/backend pair."""

    provider: ExecutionBackendProvider
    prepared_ref: str
    metadata_json: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class PreparedRuntimeCleanupRequest:
    """Inputs required to best-effort clean up one prepared runtime ref."""

    execution_backend_id: str
    provider: ExecutionBackendProvider
    prepared_ref: str
    metadata_json: dict[str, Any] | None = None


class PreparedRuntimeBuilder(Protocol):
    """Create and optionally clean up provider-prepared runtime refs."""

    async def build_prepared_runtime(
        self,
        request: PreparedRuntimeBuildRequest,
    ) -> PreparedRuntimeBuildResult:
        """Prepare one provider runtime ref from an existing built image."""

    async def delete_prepared_runtime(
        self,
        request: PreparedRuntimeCleanupRequest,
    ) -> None:
        """Best-effort delete one previously prepared runtime ref."""


class PreparedRuntimeBuildFailure(RuntimeError):
    """Raised when provider runtime preparation fails for user-actionable reasons."""


class PreparedRuntimeBuildPlatformError(RuntimeError):
    """Raised when the platform cannot complete provider runtime preparation."""


class InMemoryPreparedRuntimeBuilder:
    """Deterministic test-only prepared runtime builder."""

    def __init__(self) -> None:
        self._results: dict[
            tuple[str, str],
            PreparedRuntimeBuildResult,
        ] = {}
        self._deleted_refs: set[tuple[str, str]] = set()

    async def build_prepared_runtime(
        self,
        request: PreparedRuntimeBuildRequest,
    ) -> PreparedRuntimeBuildResult:
        prepared_ref = build_prepared_runtime_ref(
            version_id=request.version_id,
            execution_backend_id=request.execution_backend_id,
        )
        result = PreparedRuntimeBuildResult(
            provider=ExecutionBackendProvider.E2B,
            prepared_ref=prepared_ref,
            metadata_json={
                "template_id": f"tpl_{request.version_id}_{request.execution_backend_id}",
                "build_id": (
                    f"memory-prepared-runtime/{request.version_id}"
                    f"/{request.execution_backend_id}"
                ),
                "template_name": prepared_ref,
            },
        )
        self._results[(request.version_id, request.execution_backend_id)] = result
        return result

    async def delete_prepared_runtime(
        self,
        request: PreparedRuntimeCleanupRequest,
    ) -> None:
        self._deleted_refs.add((request.execution_backend_id, request.prepared_ref))

    def get_result(
        self,
        *,
        version_id: str,
        execution_backend_id: str,
    ) -> PreparedRuntimeBuildResult | None:
        """Return one stored prepared runtime result for tests."""
        return self._results.get((version_id, execution_backend_id))

    def was_deleted(
        self,
        *,
        execution_backend_id: str,
        prepared_ref: str,
    ) -> bool:
        """Return whether one prepared runtime delete was requested."""
        return (execution_backend_id, prepared_ref) in self._deleted_refs


class E2BPreparedRuntimeBuilder:
    """Prepare backend-pinned E2B templates from built runtime images."""

    def __init__(
        self,
        *,
        backend_resolver: ExecutionBackendResolver,
        registry_service_account_json: str | dict[str, Any] | None = None,
        build_template: (
            Callable[[str, str, dict[str, Any], str], Awaitable[Any]] | None
        ) = None,
        lookup_template_id: Callable[[str, str], str | None] | None = None,
        delete_template: Callable[[str, str], None] | None = None,
        template_alias_lookup_timeout_seconds: float = 30.0,
        template_alias_lookup_poll_interval_seconds: float = 1.0,
    ) -> None:
        self._backend_resolver = backend_resolver
        self._registry_service_account_json = _parse_registry_service_account_json(
            registry_service_account_json
        )
        self._build_template_fn = build_template
        self._lookup_template_id_fn = lookup_template_id
        self._delete_template_fn = delete_template
        self._template_alias_lookup_timeout_seconds = (
            template_alias_lookup_timeout_seconds
        )
        self._template_alias_lookup_poll_interval_seconds = (
            template_alias_lookup_poll_interval_seconds
        )

    async def build_prepared_runtime(
        self,
        request: PreparedRuntimeBuildRequest,
    ) -> PreparedRuntimeBuildResult:
        backend = await self._backend_resolver.resolve_backend(
            request.execution_backend_id
        )
        if backend.provider is not ExecutionBackendProvider.E2B:
            raise PreparedRuntimeBuildFailure(
                f"Prepared runtime provider {backend.provider.value!r} is not supported yet."
            )
        if not isinstance(backend.config, ResolvedE2BExecutionBackendConfig):
            raise PreparedRuntimeBuildPlatformError(
                "Resolved execution backend config did not match provider 'e2b'."
            )

        prepared_ref = build_prepared_runtime_ref(
            version_id=request.version_id,
            execution_backend_id=request.execution_backend_id,
        )
        try:
            build_info = await self._build_template(
                api_key=backend.config.api_key,
                runtime_image_ref=request.runtime_image_ref,
                prepared_ref=prepared_ref,
            )
        except Exception as exc:
            raise self._normalize_build_exception(exc) from exc

        template_id = getattr(build_info, "template_id", None)
        build_id = getattr(build_info, "build_id", None)
        template_name = getattr(build_info, "name", None)
        if not isinstance(template_id, str) or not template_id.strip():
            raise PreparedRuntimeBuildPlatformError(
                "Prepared runtime build succeeded but did not report a template_id."
            )
        if not isinstance(build_id, str) or not build_id.strip():
            raise PreparedRuntimeBuildPlatformError(
                "Prepared runtime build succeeded but did not report a build_id."
            )
        try:
            template_id = await self._await_template_alias_resolution(
                api_key=backend.config.api_key,
                prepared_ref=prepared_ref,
            )
        except Exception:
            await self._best_effort_delete_template(
                api_key=backend.config.api_key,
                template_id=template_id,
            )
            raise
        metadata = {
            "template_id": template_id,
            "build_id": build_id,
            "template_name": template_name,
        }
        return PreparedRuntimeBuildResult(
            provider=ExecutionBackendProvider.E2B,
            prepared_ref=prepared_ref,
            metadata_json={key: value for key, value in metadata.items() if value},
        )

    async def delete_prepared_runtime(
        self,
        request: PreparedRuntimeCleanupRequest,
    ) -> None:
        if request.provider is not ExecutionBackendProvider.E2B:
            return

        backend = await self._backend_resolver.resolve_backend(
            request.execution_backend_id
        )
        if backend.provider is not ExecutionBackendProvider.E2B:
            return
        if not isinstance(backend.config, ResolvedE2BExecutionBackendConfig):
            return

        template_id = _extract_template_id(request.metadata_json)
        if template_id is None:
            template_id = await asyncio.to_thread(
                self._lookup_template_id,
                backend.config.api_key,
                request.prepared_ref,
            )
        if template_id is None:
            return
        await asyncio.to_thread(
            self._delete_template,
            backend.config.api_key,
            template_id,
        )

    async def _build_template(
        self,
        *,
        api_key: str,
        runtime_image_ref: str,
        prepared_ref: str,
    ) -> Any:
        if self._build_template_fn is not None:
            return await self._build_template_fn(
                api_key,
                runtime_image_ref,
                self._require_registry_service_account_json(),
                prepared_ref,
            )

        from e2b import AsyncTemplate

        template = AsyncTemplate().from_gcp_registry(
            runtime_image_ref,
            service_account_json=self._require_registry_service_account_json(),
        )
        return await AsyncTemplate.build(
            template,
            name=prepared_ref,
            tags=[
                "agent-host",
                "prepared-runtime",
                f"prepared-ref-{prepared_ref}",
            ],
            api_key=api_key,
        )

    async def _await_template_alias_resolution(
        self,
        *,
        api_key: str,
        prepared_ref: str,
    ) -> str:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._template_alias_lookup_timeout_seconds

        while True:
            template_id = await asyncio.to_thread(
                self._lookup_template_id,
                api_key,
                prepared_ref,
            )
            if template_id is not None:
                return template_id
            if loop.time() >= deadline:
                raise PreparedRuntimeBuildPlatformError(
                    "Prepared runtime build succeeded but the template alias did not become resolvable."
                )
            await asyncio.sleep(self._template_alias_lookup_poll_interval_seconds)

    def _require_registry_service_account_json(self) -> dict[str, Any]:
        if self._registry_service_account_json is None:
            raise PreparedRuntimeBuildPlatformError(
                "Prepared runtime registry service account JSON is not configured."
            )
        return self._registry_service_account_json

    def _lookup_template_id(
        self,
        api_key: str,
        prepared_ref: str,
    ) -> str | None:
        if self._lookup_template_id_fn is not None:
            return self._lookup_template_id_fn(api_key, prepared_ref)

        from e2b.api import ApiClient
        from e2b.api.client.api.templates import get_templates_aliases_alias
        from e2b.api.client.models.template_alias_response import TemplateAliasResponse
        from e2b.connection_config import ConnectionConfig

        connection = ConnectionConfig(api_key=api_key)
        with ApiClient(connection, require_api_key=True) as client:
            response = get_templates_aliases_alias.sync_detailed(
                prepared_ref,
                client=client,
            )
        if response.status_code == HTTPStatus.NOT_FOUND:
            return None
        parsed = response.parsed
        if response.status_code == HTTPStatus.OK and isinstance(
            parsed, TemplateAliasResponse
        ):
            return parsed.template_id
        raise PreparedRuntimeBuildPlatformError(
            "Prepared runtime template alias lookup failed."
        )

    def _delete_template(
        self,
        api_key: str,
        template_id: str,
    ) -> None:
        if self._delete_template_fn is not None:
            self._delete_template_fn(api_key, template_id)
            return

        from e2b.api import ApiClient
        from e2b.api.client.api.templates import delete_templates_template_id
        from e2b.connection_config import ConnectionConfig

        connection = ConnectionConfig(api_key=api_key)
        with ApiClient(connection, require_api_key=True) as client:
            response = delete_templates_template_id.sync_detailed(
                template_id,
                client=client,
            )
        if response.status_code in {HTTPStatus.NOT_FOUND, HTTPStatus.NO_CONTENT}:
            return
        raise PreparedRuntimeBuildPlatformError(
            "Prepared runtime template cleanup failed."
        )

    async def _best_effort_delete_template(
        self,
        *,
        api_key: str,
        template_id: str,
    ) -> None:
        try:
            await asyncio.to_thread(
                self._delete_template,
                api_key,
                template_id,
            )
        except Exception:
            return

    @staticmethod
    def _normalize_build_exception(exc: Exception) -> Exception:
        from e2b import exceptions as e2b_exceptions

        message = str(exc) or "Prepared runtime build failed."
        if isinstance(
            exc,
            (
                e2b_exceptions.AuthenticationException,
                e2b_exceptions.BuildException,
                e2b_exceptions.InvalidArgumentException,
                e2b_exceptions.TemplateException,
            ),
        ):
            return PreparedRuntimeBuildFailure(message)
        if isinstance(
            exc,
            (
                e2b_exceptions.RateLimitException,
                e2b_exceptions.TimeoutException,
            ),
        ):
            return PreparedRuntimeBuildPlatformError(message)
        if isinstance(
            exc,
            (
                PreparedRuntimeBuildPlatformError,
                PreparedRuntimeBuildFailure,
            ),
        ):
            return exc
        return PreparedRuntimeBuildPlatformError(message)


def build_prepared_runtime_ref(*, version_id: str, execution_backend_id: str) -> str:
    """Return a deterministic internal ref used to address one prepared runtime."""
    raw = "-".join(
        [
            "dari",
            version_id.removeprefix("ver_"),
            execution_backend_id.removeprefix("execb_"),
        ]
    ).lower()
    return _PREPARED_REF_SANITIZER.sub("-", raw).strip("-")


def resolve_prepared_runtime_launch_ref(
    *,
    provider: ExecutionBackendProvider,
    prepared_ref: str,
    metadata_json: dict[str, Any] | None,
) -> str:
    """Return the provider-native launch reference for one prepared runtime."""
    if provider is ExecutionBackendProvider.E2B:
        build_id = _extract_build_id(metadata_json)
        if build_id is None:
            raise RuntimeError(
                "E2B prepared runtime metadata did not contain build_id."
            )
        return f"{prepared_ref}:{build_id}"
    return prepared_ref


def _extract_build_id(metadata_json: dict[str, Any] | None) -> str | None:
    if not isinstance(metadata_json, dict):
        return None
    raw_build_id = metadata_json.get("build_id")
    if not isinstance(raw_build_id, str) or not raw_build_id.strip():
        return None
    return raw_build_id


def _extract_template_id(metadata_json: dict[str, Any] | None) -> str | None:
    if not isinstance(metadata_json, dict):
        return None
    raw_template_id = metadata_json.get("template_id")
    if not isinstance(raw_template_id, str) or not raw_template_id.strip():
        return None
    return raw_template_id


def _parse_registry_service_account_json(
    value: str | dict[str, Any] | None,
) -> dict[str, Any] | None:
    if value is None:
        return None
    if isinstance(value, dict):
        return value
    raw = value.strip()
    if not raw:
        return None
    try:
        decoded = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(
            "PREPARED_RUNTIME_REGISTRY_SERVICE_ACCOUNT_JSON must be a JSON object."
        ) from exc
    if not isinstance(decoded, dict):
        raise ValueError(
            "PREPARED_RUNTIME_REGISTRY_SERVICE_ACCOUNT_JSON must decode to a JSON object."
        )
    return decoded
