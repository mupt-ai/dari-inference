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
from ..storage.source_snapshots import (
    build_source_snapshot_archive,
    extract_source_snapshot_archive,
)

_MANAGED_TYPESCRIPT_RUNTIME = "typescript"
_PINNED_TSX_VERSION = "4.20.6"
_PINNED_PI_NPM_VERSION = "0.70.6"
_MANAGED_TYPESCRIPT_RUNTIME_ERROR_PREFIX = "DARI_MANAGED_TYPESCRIPT_RUNTIME_ERROR:"
_MANAGED_PI_RUNTIME_ERROR_PREFIX = "DARI_MANAGED_PI_RUNTIME_ERROR:"
_AUGMENTED_DOCKERFILE_NAME = "Dockerfile.dari-managed"
_DEFAULT_BUNDLE_DEST = "/bundle"


class E2BPreparedRuntimeBuilder:
    """Prepare manifest-backed E2B templates from one source bundle + Dockerfile."""

    def __init__(
        self,
        *,
        build_template_from_archive: (
            Callable[
                [str, bytes, str | None, str, int | None, int | None],
                Awaitable[Any],
            ]
            | None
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
                managed_tool_runtimes=request.managed_tool_runtimes,
                install_pi_runtime=request.install_pi_runtime,
                cpu_count=request.cpu_count,
                memory_mb=request.memory_mb,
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
        dockerfile_path: str | None,
        prepared_ref: str,
        managed_tool_runtimes: tuple[str, ...],
        install_pi_runtime: bool,
        cpu_count: int | None,
        memory_mb: int | None,
    ) -> Any:
        if self._build_template_from_archive_fn is not None and (
            (
                _MANAGED_TYPESCRIPT_RUNTIME not in managed_tool_runtimes
                and not install_pi_runtime
            )
            or dockerfile_path is None
        ):
            return await self._build_template_from_archive_fn(
                api_key,
                source_archive_bytes,
                dockerfile_path,
                prepared_ref,
                cpu_count,
                memory_mb,
            )

        with TemporaryDirectory(prefix="agent-host-manifest-template-") as temp_dir:
            temp_root = Path(temp_dir)
            archive_path = temp_root / "bundle.tar.gz"
            archive_path.write_bytes(source_archive_bytes)
            bundle_root = temp_root / "bundle"
            extract_source_snapshot_archive(archive_path, bundle_root)

            if dockerfile_path is None:
                template = _build_base_image_template(
                    bundle_root=bundle_root,
                    managed_tool_runtimes=managed_tool_runtimes,
                    install_pi_runtime=install_pi_runtime,
                )
                return await _build_with_resources(
                    template,
                    alias=prepared_ref,
                    api_key=api_key,
                    cpu_count=cpu_count,
                    memory_mb=memory_mb,
                )

            effective_dockerfile_path = dockerfile_path
            if (
                _MANAGED_TYPESCRIPT_RUNTIME in managed_tool_runtimes
                or install_pi_runtime
            ):
                effective_dockerfile_path = _write_augmented_dockerfile(
                    bundle_root=bundle_root,
                    dockerfile_path=dockerfile_path,
                    managed_tool_runtimes=managed_tool_runtimes,
                    install_pi_runtime=install_pi_runtime,
                )
                if self._build_template_from_archive_fn is not None:
                    rebuilt_archive = build_source_snapshot_archive(
                        bundle_root,
                        temp_root / "bundle-for-build.tar.gz",
                    )
                    return await self._build_template_from_archive_fn(
                        api_key,
                        rebuilt_archive.archive_path.read_bytes(),
                        effective_dockerfile_path,
                        prepared_ref,
                        cpu_count,
                        memory_mb,
                    )

            dockerfile = bundle_root / effective_dockerfile_path
            template = AsyncTemplate(file_context_path=bundle_root).from_dockerfile(
                str(dockerfile)
            )
            return await _build_with_resources(
                template,
                alias=prepared_ref,
                api_key=api_key,
                cpu_count=cpu_count,
                memory_mb=memory_mb,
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
        managed_runtime_error = _extract_managed_runtime_error(message)
        if managed_runtime_error is not None:
            return PreparedRuntimeBuildFailure(managed_runtime_error)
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


def _build_base_image_template(
    *,
    bundle_root: Path,
    managed_tool_runtimes: tuple[str, ...],
    install_pi_runtime: bool,
) -> Any:
    template = (
        AsyncTemplate(file_context_path=bundle_root)
        .from_base_image()
        .copy(".", _DEFAULT_BUNDLE_DEST)
        .set_workdir(_DEFAULT_BUNDLE_DEST)
    )
    if _MANAGED_TYPESCRIPT_RUNTIME in managed_tool_runtimes:
        template = template.run_cmd(_managed_typescript_install_command())
    if install_pi_runtime:
        template = template.run_cmd(_managed_pi_install_command())
    return template


def _managed_typescript_install_command() -> str:
    return (
        "set -eu; "
        "if ! command -v node >/dev/null 2>&1; then "
        f"echo '{_MANAGED_TYPESCRIPT_RUNTIME_ERROR_PREFIX} final runtime image must provide node to run managed TypeScript tools.' >&2; "
        "exit 1; "
        "fi; "
        "if ! command -v npm >/dev/null 2>&1; then "
        f"echo '{_MANAGED_TYPESCRIPT_RUNTIME_ERROR_PREFIX} final runtime image must provide npm to install managed TypeScript tools.' >&2; "
        "exit 1; "
        "fi; "
        f"if ! npm install -g --no-fund --no-audit 'tsx@{_PINNED_TSX_VERSION}'; then "
        f"echo '{_MANAGED_TYPESCRIPT_RUNTIME_ERROR_PREFIX} failed to install pinned tsx@{_PINNED_TSX_VERSION} in the final runtime image.' >&2; "
        "exit 1; "
        "fi; "
        "if ! command -v tsx >/dev/null 2>&1; then "
        f"echo '{_MANAGED_TYPESCRIPT_RUNTIME_ERROR_PREFIX} final runtime image did not expose tsx on PATH after installation.' >&2; "
        "exit 1; "
        "fi"
    )


def _managed_pi_install_command() -> str:
    return (
        "set -eu; "
        "if ! command -v node >/dev/null 2>&1; then "
        f"echo '{_MANAGED_PI_RUNTIME_ERROR_PREFIX} final runtime image must provide node to run Pi harness.' >&2; "
        "exit 1; "
        "fi; "
        "if ! command -v npm >/dev/null 2>&1; then "
        f"echo '{_MANAGED_PI_RUNTIME_ERROR_PREFIX} final runtime image must provide npm to install Pi harness.' >&2; "
        "exit 1; "
        "fi; "
        "rm -rf /opt/dari-pi-sdk; "
        "mkdir -p /opt/dari-pi-sdk; "
        "cd /opt/dari-pi-sdk; "
        "npm init -y >/dev/null; "
        "if ! npm install --ignore-scripts --no-fund --no-audit --loglevel=error --no-save "
        f"'@mariozechner/pi-ai@{_PINNED_PI_NPM_VERSION}' "
        f"'@mariozechner/pi-coding-agent@{_PINNED_PI_NPM_VERSION}'; then "
        f"echo '{_MANAGED_PI_RUNTIME_ERROR_PREFIX} failed to install pinned Pi packages.' >&2; "
        "exit 1; "
        "fi; "
        "mkdir -p node_modules/@mupt-ai; "
        "ln -s ../@mariozechner/pi-coding-agent node_modules/@mupt-ai/pi-coding-agent"
    )


def _write_augmented_dockerfile(
    *,
    bundle_root: Path,
    dockerfile_path: str,
    managed_tool_runtimes: tuple[str, ...],
    install_pi_runtime: bool,
) -> str:
    dockerfile = bundle_root / dockerfile_path
    original = dockerfile.read_text(encoding="utf-8")
    augmented = dockerfile.with_name(_AUGMENTED_DOCKERFILE_NAME)
    managed_blocks = []
    if _MANAGED_TYPESCRIPT_RUNTIME in managed_tool_runtimes:
        managed_blocks.append(_build_managed_typescript_runtime_block())
    if install_pi_runtime:
        managed_blocks.append(_build_managed_pi_runtime_block())
    managed_block = "\n".join(managed_blocks)
    augmented.write_text(
        (
            original
            + ("\n" if not original.endswith("\n") else "")
            + "\n# Agent Host managed TypeScript runtime support\n"
            + managed_block
        ),
        encoding="utf-8",
    )
    return augmented.relative_to(bundle_root).as_posix()


def _build_managed_typescript_runtime_block() -> str:
    return (
        "RUN set -eu; \\\n"
        "    if ! command -v node >/dev/null 2>&1; then \\\n"
        f"        echo '{_MANAGED_TYPESCRIPT_RUNTIME_ERROR_PREFIX} final runtime image must provide node to run managed TypeScript tools.' >&2; \\\n"
        "        exit 1; \\\n"
        "    fi; \\\n"
        "    if ! command -v npm >/dev/null 2>&1; then \\\n"
        f"        echo '{_MANAGED_TYPESCRIPT_RUNTIME_ERROR_PREFIX} final runtime image must provide npm to install managed TypeScript tools.' >&2; \\\n"
        "        exit 1; \\\n"
        "    fi; \\\n"
        f"    if ! npm install -g --no-fund --no-audit 'tsx@{_PINNED_TSX_VERSION}'; then \\\n"
        f"        echo '{_MANAGED_TYPESCRIPT_RUNTIME_ERROR_PREFIX} failed to install pinned tsx@{_PINNED_TSX_VERSION} in the final runtime image.' >&2; \\\n"
        "        exit 1; \\\n"
        "    fi; \\\n"
        "    if ! command -v tsx >/dev/null 2>&1; then \\\n"
        f"        echo '{_MANAGED_TYPESCRIPT_RUNTIME_ERROR_PREFIX} final runtime image did not expose tsx on PATH after installation.' >&2; \\\n"
        "        exit 1; \\\n"
        "    fi\n"
    )


def _build_managed_pi_runtime_block() -> str:
    return (
        "RUN set -eu; \\\n"
        "    if ! command -v node >/dev/null 2>&1; then \\\n"
        f"        echo '{_MANAGED_PI_RUNTIME_ERROR_PREFIX} final runtime image must provide node to run Pi harness.' >&2; \\\n"
        "        exit 1; \\\n"
        "    fi; \\\n"
        "    if ! command -v npm >/dev/null 2>&1; then \\\n"
        f"        echo '{_MANAGED_PI_RUNTIME_ERROR_PREFIX} final runtime image must provide npm to install Pi harness.' >&2; \\\n"
        "        exit 1; \\\n"
        "    fi; \\\n"
        "    rm -rf /opt/dari-pi-sdk; \\\n"
        "    mkdir -p /opt/dari-pi-sdk; \\\n"
        "    cd /opt/dari-pi-sdk; \\\n"
        "    npm init -y >/dev/null; \\\n"
        "    if ! npm install --ignore-scripts --no-fund --no-audit --loglevel=error --no-save \\\n"
        f"        '@mariozechner/pi-ai@{_PINNED_PI_NPM_VERSION}' \\\n"
        f"        '@mariozechner/pi-coding-agent@{_PINNED_PI_NPM_VERSION}'; then \\\n"
        f"        echo '{_MANAGED_PI_RUNTIME_ERROR_PREFIX} failed to install pinned Pi packages.' >&2; \\\n"
        "        exit 1; \\\n"
        "    fi; \\\n"
        "    mkdir -p node_modules/@mupt-ai; \\\n"
        "    ln -s ../@mariozechner/pi-coding-agent node_modules/@mupt-ai/pi-coding-agent\n"
    )


def _extract_managed_runtime_error(message: str) -> str | None:
    for prefix in (
        _MANAGED_TYPESCRIPT_RUNTIME_ERROR_PREFIX,
        _MANAGED_PI_RUNTIME_ERROR_PREFIX,
    ):
        if prefix in message:
            return message[message.index(prefix) :].splitlines()[0].strip()
    return None


def _extract_template_id(metadata_json: dict[str, Any] | None) -> str | None:
    if not isinstance(metadata_json, dict):
        return None
    raw_template_id = metadata_json.get("template_id")
    if not isinstance(raw_template_id, str) or not raw_template_id.strip():
        return None
    return raw_template_id


async def _build_with_resources(
    template: Any,
    *,
    alias: str,
    api_key: str,
    cpu_count: int | None,
    memory_mb: int | None,
) -> Any:
    """Invoke AsyncTemplate.build, forwarding only the resource knobs that are set.

    The E2B SDK defaults (2 cpu / 1024 mb) should stand when the manifest leaves
    resources unset, so avoid passing None through.
    """
    if cpu_count is not None and memory_mb is not None:
        return await AsyncTemplate.build(
            template,
            alias=alias,
            api_key=api_key,
            cpu_count=cpu_count,
            memory_mb=memory_mb,
        )
    if cpu_count is not None:
        return await AsyncTemplate.build(
            template,
            alias=alias,
            api_key=api_key,
            cpu_count=cpu_count,
        )
    if memory_mb is not None:
        return await AsyncTemplate.build(
            template,
            alias=alias,
            api_key=api_key,
            memory_mb=memory_mb,
        )
    return await AsyncTemplate.build(
        template,
        alias=alias,
        api_key=api_key,
    )
