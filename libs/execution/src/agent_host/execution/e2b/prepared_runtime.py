"""E2B-backed prepared runtime builder."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from http import HTTPStatus
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any

from e2b import AsyncTemplate, exceptions as e2b_exceptions
from e2b.api import ApiClient
from e2b.api.client.api.templates import (
    delete_templates_template_id,
    get_templates_aliases_alias,
)
from e2b.api.client.models.template_alias_response import TemplateAliasResponse
from e2b.connection_config import ConnectionConfig

from agent_host.domain import ExecutionBackendProvider

from ..runtime.prepared import (
    PreparedRuntimeBuildFailure,
    PreparedRuntimeBuildPlatformError,
    PreparedRuntimeBuildRequest,
    PreparedRuntimeBuildResult,
    PreparedRuntimeCleanupRequest,
    build_prepared_runtime_ref,
)
from ..storage.source_snapshots import extract_source_snapshot_archive
from .runtime_config import ResolvedE2BExecutionBackendConfig

if TYPE_CHECKING:
    from ..backends.control_plane import ExecutionBackendResolver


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
        build_template_from_archive: (
            Callable[[str, bytes, str, str], Awaitable[Any]] | None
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
        self._build_template_from_archive_fn = build_template_from_archive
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
        target = await self._resolve_build_target(
            execution_backend_id=request.execution_backend_id,
            provider=request.provider,
            provider_api_key=request.provider_api_key,
        )
        prepared_ref = build_prepared_runtime_ref(
            version_id=request.version_id,
            execution_backend_id=request.execution_backend_id,
            provider=target.provider,
        )
        try:
            if request.source_archive_bytes is not None:
                dockerfile_path = _require_dockerfile_path(request.dockerfile_path)
                build_info = await self._build_template_from_archive(
                    api_key=target.api_key,
                    source_archive_bytes=request.source_archive_bytes,
                    dockerfile_path=dockerfile_path,
                    prepared_ref=prepared_ref,
                )
            else:
                runtime_image_ref = _require_runtime_image_ref(
                    request.runtime_image_ref
                )
                build_info = await self._build_template(
                    api_key=target.api_key,
                    runtime_image_ref=runtime_image_ref,
                    prepared_ref=prepared_ref,
                )
        except Exception as exc:
            raise self._normalize_build_exception(exc) from exc

        template_id = getattr(build_info, "template_id", None)
        if not isinstance(template_id, str) or not template_id.strip():
            raise PreparedRuntimeBuildPlatformError(
                "Prepared runtime build succeeded but did not report a template_id."
            )
        metadata = {"template_id": template_id}
        if request.source_archive_bytes is None:
            build_id = getattr(build_info, "build_id", None)
            template_name = getattr(build_info, "name", None)
            if not isinstance(build_id, str) or not build_id.strip():
                raise PreparedRuntimeBuildPlatformError(
                    "Prepared runtime build succeeded but did not report a build_id."
                )
            try:
                template_id = await self._await_template_alias_resolution(
                    api_key=target.api_key,
                    prepared_ref=prepared_ref,
                )
            except Exception:
                await self._best_effort_delete_template(
                    api_key=target.api_key,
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

        target = await self._resolve_build_target(
            execution_backend_id=request.execution_backend_id,
            provider=request.provider,
            provider_api_key=request.provider_api_key,
        )
        template_id = _extract_template_id(request.metadata_json)
        if template_id is None:
            template_id = await asyncio.to_thread(
                self._lookup_template_id,
                target.api_key,
                request.prepared_ref,
            )
        if template_id is None:
            return
        await asyncio.to_thread(
            self._delete_template,
            target.api_key,
            template_id,
        )

    async def _resolve_build_target(
        self,
        *,
        execution_backend_id: str | None,
        provider: ExecutionBackendProvider | None,
        provider_api_key: str | None,
    ) -> "_ResolvedPreparedRuntimeTarget":
        if execution_backend_id is not None:
            if provider_api_key is not None:
                raise PreparedRuntimeBuildPlatformError(
                    "Prepared runtime request must not include provider_api_key when execution_backend_id is set."
                )
            backend = await self._backend_resolver.resolve_backend(execution_backend_id)
            if provider is not None and provider is not backend.provider:
                raise PreparedRuntimeBuildFailure(
                    "Prepared runtime request provider did not match the execution backend provider."
                )
            if backend.provider is not ExecutionBackendProvider.E2B:
                raise PreparedRuntimeBuildFailure(
                    f"Prepared runtime provider {backend.provider.value!r} is not supported yet."
                )
            if not isinstance(backend.config, ResolvedE2BExecutionBackendConfig):
                raise PreparedRuntimeBuildPlatformError(
                    "Resolved execution backend config did not match provider 'e2b'."
                )
            return _ResolvedPreparedRuntimeTarget(
                provider=backend.provider,
                api_key=backend.config.api_key,
            )

        if provider is not ExecutionBackendProvider.E2B:
            provider_label = "unknown" if provider is None else provider.value
            raise PreparedRuntimeBuildFailure(
                f"Prepared runtime provider {provider_label!r} is not supported yet."
            )
        if not isinstance(provider_api_key, str) or not provider_api_key.strip():
            raise PreparedRuntimeBuildPlatformError(
                "Prepared runtime request must include provider_api_key when execution_backend_id is omitted."
            )
        return _ResolvedPreparedRuntimeTarget(
            provider=provider,
            api_key=provider_api_key,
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

        template = AsyncTemplate().from_gcp_registry(
            runtime_image_ref,
            service_account_json=self._require_registry_service_account_json(),
        )
        return await AsyncTemplate.build(
            template,
            alias=prepared_ref,
            api_key=api_key,
        )

    async def _build_template_from_archive(
        self,
        *,
        api_key: str,
        source_archive_bytes: bytes,
        dockerfile_path: str,
        prepared_ref: str,
    ) -> Any:
        if self._build_template_from_archive_fn is not None:
            return await self._build_template_from_archive_fn(
                api_key,
                source_archive_bytes,
                dockerfile_path,
                prepared_ref,
            )

        with TemporaryDirectory(prefix="agent-host-manifest-template-") as temp_dir:
            temp_root = Path(temp_dir)
            archive_path = temp_root / "bundle.tar.gz"
            archive_path.write_bytes(source_archive_bytes)
            bundle_root = temp_root / "bundle"
            extract_source_snapshot_archive(archive_path, bundle_root)
            dockerfile = bundle_root / dockerfile_path
            template = AsyncTemplate(file_context_path=bundle_root).from_dockerfile(
                str(dockerfile)
            )
            return await AsyncTemplate.build(
                template,
                alias=prepared_ref,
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


@dataclass(frozen=True, slots=True)
class _ResolvedPreparedRuntimeTarget:
    provider: ExecutionBackendProvider
    api_key: str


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


def _require_dockerfile_path(value: str | None) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PreparedRuntimeBuildPlatformError(
            "Prepared runtime request must include dockerfile_path when source_archive_bytes is set."
        )
    return value


def _require_runtime_image_ref(value: str | None) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PreparedRuntimeBuildPlatformError(
            "Prepared runtime request must include runtime_image_ref when source_archive_bytes is omitted."
        )
    return value


def _extract_template_id(metadata_json: dict[str, Any] | None) -> str | None:
    if not isinstance(metadata_json, dict):
        return None
    raw_template_id = metadata_json.get("template_id")
    if not isinstance(raw_template_id, str) or not raw_template_id.strip():
        return None
    return raw_template_id
