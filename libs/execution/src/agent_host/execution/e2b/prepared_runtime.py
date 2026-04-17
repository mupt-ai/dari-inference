"""E2B-backed prepared runtime builder."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from http import HTTPStatus
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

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


class E2BPreparedRuntimeBuilder:
    """Prepare manifest-backed E2B templates from one source bundle + Dockerfile."""

    def __init__(
        self,
        *,
        build_template_from_archive: (
            Callable[[str, bytes, str, str], Awaitable[Any]] | None
        ) = None,
        lookup_template_id: Callable[[str, str], str | None] | None = None,
        delete_template: Callable[[str, str], None] | None = None,
    ) -> None:
        self._build_template_from_archive_fn = build_template_from_archive
        self._lookup_template_id_fn = lookup_template_id
        self._delete_template_fn = delete_template

    async def build_prepared_runtime(
        self,
        request: PreparedRuntimeBuildRequest,
    ) -> PreparedRuntimeBuildResult:
        if request.provider is not ExecutionBackendProvider.E2B:
            raise PreparedRuntimeBuildFailure(
                f"Prepared runtime provider {request.provider.value!r} is not supported yet."
            )
        if not request.provider_api_key.strip():
            raise PreparedRuntimeBuildPlatformError(
                "Prepared runtime request must include provider_api_key."
            )
        prepared_ref = build_prepared_runtime_ref(
            version_id=request.version_id,
            provider=request.provider,
        )
        try:
            build_info = await self._build_template_from_archive(
                api_key=request.provider_api_key,
                source_archive_bytes=request.source_archive_bytes,
                dockerfile_path=request.dockerfile_path,
                prepared_ref=prepared_ref,
            )
        except Exception as exc:
            raise self._normalize_build_exception(exc) from exc

        template_id = getattr(build_info, "template_id", None)
        if not isinstance(template_id, str) or not template_id.strip():
            raise PreparedRuntimeBuildPlatformError(
                "Prepared runtime build succeeded but did not report a template_id."
            )
        return PreparedRuntimeBuildResult(
            provider=ExecutionBackendProvider.E2B,
            prepared_ref=prepared_ref,
            metadata_json={"template_id": template_id},
        )

    async def delete_prepared_runtime(
        self,
        request: PreparedRuntimeCleanupRequest,
    ) -> None:
        if request.provider is not ExecutionBackendProvider.E2B:
            return
        template_id = _extract_template_id(request.metadata_json)
        if template_id is None:
            template_id = await asyncio.to_thread(
                self._lookup_template_id,
                request.provider_api_key,
                request.prepared_ref,
            )
        if template_id is None:
            return
        await asyncio.to_thread(
            self._delete_template,
            request.provider_api_key,
            template_id,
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


def _extract_template_id(metadata_json: dict[str, Any] | None) -> str | None:
    if not isinstance(metadata_json, dict):
        return None
    raw_template_id = metadata_json.get("template_id")
    if not isinstance(raw_template_id, str) or not raw_template_id.strip():
        return None
    return raw_template_id
