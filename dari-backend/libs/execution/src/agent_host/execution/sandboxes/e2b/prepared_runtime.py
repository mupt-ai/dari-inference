"""E2B-backed prepared runtime builder."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path
import shlex
import shutil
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

from agent_host.domain import ExecutionBackendProvider, StorageBindingProvider

from ...runtime.prepared import (
    PreparedRuntimeBuildFailure,
    PreparedRuntimeBuildPlatformError,
    PreparedRuntimeBuildRequest,
    PreparedRuntimeBuildResult,
    PreparedRuntimeCleanupRequest,
    build_prepared_runtime_ref,
)
from ...storage.source_snapshots import (
    build_source_snapshot_archive,
    extract_source_snapshot_archive,
)

_MANAGED_TYPESCRIPT_RUNTIME = "typescript"
_PINNED_TSX_VERSION = "4.20.6"
_PI_RUNTIME_PACKAGES_SOURCE_DIR = Path("/opt/dari-pi-sdk-packages")
_PI_RUNTIME_PACKAGES_BUNDLE_DIR = Path(".dari/pi-runtime-packages")
_MANAGED_TYPESCRIPT_RUNTIME_ERROR_PREFIX = "DARI_MANAGED_TYPESCRIPT_RUNTIME_ERROR:"
_MANAGED_PI_RUNTIME_ERROR_PREFIX = "DARI_MANAGED_PI_RUNTIME_ERROR:"
_AUGMENTED_DOCKERFILE_NAME = "Dockerfile.dari-managed"
_DEFAULT_BUNDLE_DEST = "/workspace"
_DEFAULT_RUNTIME_OWNER = "1001:1001"
_DEFAULT_RUNTIME_USER = "user"


@dataclass(frozen=True, slots=True)
class _ManagedBasePlan:
    base_image: str
    apt_packages: tuple[str, ...]
    run_commands: tuple[str, ...]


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
                sandbox_runtimes=request.sandbox_runtimes or {},
                apt_packages=request.apt_packages,
                setup_script=request.setup_script,
                cpu_count=request.cpu_count,
                memory_mb=request.memory_mb,
                storage_fuse_provider=request.storage_fuse_provider,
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
        sandbox_runtimes: dict[str, str],
        apt_packages: tuple[str, ...],
        setup_script: str | None,
        cpu_count: int | None,
        memory_mb: int | None,
        storage_fuse_provider: StorageBindingProvider | None,
    ) -> Any:
        needs_managed_base_template = bool(
            sandbox_runtimes
            or apt_packages
            or setup_script
            or storage_fuse_provider is not None
            or dockerfile_path is None
        )
        if self._build_template_from_archive_fn is not None and (
            _MANAGED_TYPESCRIPT_RUNTIME not in managed_tool_runtimes
            and not install_pi_runtime
            and not needs_managed_base_template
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

            if install_pi_runtime:
                _copy_pi_runtime_packages(bundle_root)

            if dockerfile_path is None:
                dockerfile = _write_managed_base_dockerfile(
                    bundle_root=bundle_root,
                    managed_tool_runtimes=managed_tool_runtimes,
                    install_pi_runtime=install_pi_runtime,
                    sandbox_runtimes=sandbox_runtimes,
                    apt_packages=apt_packages,
                    setup_script=setup_script,
                    storage_fuse_provider=storage_fuse_provider,
                )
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

            effective_dockerfile_path = dockerfile_path
            if (
                _MANAGED_TYPESCRIPT_RUNTIME in managed_tool_runtimes
                or install_pi_runtime
                or storage_fuse_provider is not None
            ):
                effective_dockerfile_path = _write_augmented_dockerfile(
                    bundle_root=bundle_root,
                    dockerfile_path=dockerfile_path,
                    managed_tool_runtimes=managed_tool_runtimes,
                    install_pi_runtime=install_pi_runtime,
                    storage_fuse_provider=storage_fuse_provider,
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


def _managed_base_plan(
    *,
    managed_tool_runtimes: tuple[str, ...],
    install_pi_runtime: bool,
    sandbox_runtimes: dict[str, str],
    apt_packages: tuple[str, ...],
    setup_script: str | None,
    storage_fuse_provider: StorageBindingProvider | None = None,
) -> _ManagedBasePlan:
    node_version = sandbox_runtimes.get("node")
    python_version = sandbox_runtimes.get("python")
    go_version = sandbox_runtimes.get("go")
    needs_node = (
        node_version is not None
        or _MANAGED_TYPESCRIPT_RUNTIME in managed_tool_runtimes
        or install_pi_runtime
    )

    if needs_node:
        base_image = f"node:{_node_image_variant(node_version)}"
    elif python_version is not None:
        base_image = f"python:{python_version}"
    else:
        base_image = "e2bdev/base:latest"

    system_packages = list(apt_packages)
    run_commands: list[str] = []
    if go_version is not None:
        _append_unique(system_packages, "curl")
        run_commands.append(_install_go_command(go_version))
    if python_version is not None and not base_image.startswith("python:"):
        _append_unique(system_packages, "curl")
        run_commands.append(_install_python_command(python_version))
    if _MANAGED_TYPESCRIPT_RUNTIME in managed_tool_runtimes:
        run_commands.append(_managed_typescript_install_command())
    if install_pi_runtime:
        run_commands.append(_managed_pi_install_command())
    if storage_fuse_provider is not None:
        run_commands.append(_install_storage_fuse_command(storage_fuse_provider))
    if setup_script is not None:
        run_commands.append(_setup_script_command(setup_script))
    return _ManagedBasePlan(
        base_image=base_image,
        apt_packages=tuple(system_packages),
        run_commands=tuple(run_commands),
    )


def _append_unique(items: list[str], item: str) -> None:
    if item not in items:
        items.append(item)


def _write_managed_base_dockerfile(
    *,
    bundle_root: Path,
    managed_tool_runtimes: tuple[str, ...],
    install_pi_runtime: bool,
    sandbox_runtimes: dict[str, str],
    apt_packages: tuple[str, ...],
    setup_script: str | None,
    storage_fuse_provider: StorageBindingProvider | None = None,
) -> Path:
    plan = _managed_base_plan(
        managed_tool_runtimes=managed_tool_runtimes,
        install_pi_runtime=install_pi_runtime,
        sandbox_runtimes=sandbox_runtimes,
        apt_packages=apt_packages,
        setup_script=setup_script,
        storage_fuse_provider=storage_fuse_provider,
    )
    dockerfile = bundle_root / _AUGMENTED_DOCKERFILE_NAME
    lines = [
        f"FROM {plan.base_image}",
        "USER root",
        f"COPY . {_DEFAULT_BUNDLE_DEST}",
        f"WORKDIR {_DEFAULT_BUNDLE_DEST}",
    ]
    if plan.apt_packages:
        quoted_packages = " ".join(
            shlex.quote(package) for package in plan.apt_packages
        )
        lines.append(
            "RUN apt-get update && apt-get install -y --no-install-recommends "
            + quoted_packages
            + " && rm -rf /var/lib/apt/lists/*"
        )
    lines.extend("RUN " + command for command in plan.run_commands)
    lines.append(
        "RUN chown -R "
        + shlex.quote(_DEFAULT_RUNTIME_OWNER)
        + " "
        + shlex.quote(_DEFAULT_BUNDLE_DEST)
        + " && chmod -R u+rwX "
        + shlex.quote(_DEFAULT_BUNDLE_DEST)
    )
    lines.append(f"USER {_DEFAULT_RUNTIME_USER}")
    dockerfile.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return dockerfile


# Kept as a focused unit-test helper for SDK-template construction.
def _build_base_image_template(
    *,
    bundle_root: Path,
    managed_tool_runtimes: tuple[str, ...],
    install_pi_runtime: bool,
    sandbox_runtimes: dict[str, str],
    apt_packages: tuple[str, ...],
    setup_script: str | None,
    storage_fuse_provider: StorageBindingProvider | None = None,
) -> Any:
    plan = _managed_base_plan(
        managed_tool_runtimes=managed_tool_runtimes,
        install_pi_runtime=install_pi_runtime,
        sandbox_runtimes=sandbox_runtimes,
        apt_packages=apt_packages,
        setup_script=setup_script,
        storage_fuse_provider=storage_fuse_provider,
    )
    template = (
        AsyncTemplate(file_context_path=bundle_root)
        .from_image(plan.base_image)
        .copy(".", _DEFAULT_BUNDLE_DEST)
        .set_workdir(_DEFAULT_BUNDLE_DEST)
    )
    if plan.apt_packages:
        template = template.apt_install(list(plan.apt_packages))
    for command in plan.run_commands:
        template = template.run_cmd(command)
    return template


def _node_image_variant(version: str | None) -> str:
    if version is None:
        return "20-bookworm"
    if version.isdigit():
        return f"{version}-bookworm"
    return version


def _install_go_command(version: str) -> str:
    archive_url = shlex.quote(f"https://go.dev/dl/go{version}.linux-amd64.tar.gz")
    return (
        "set -eu; "
        f"curl -fsSL {archive_url} -o /tmp/go.tgz; "
        "rm -rf /usr/local/go; "
        "tar -C /usr/local -xzf /tmp/go.tgz; "
        "ln -sf /usr/local/go/bin/go /usr/local/bin/go; "
        "rm -f /tmp/go.tgz"
    )


def _install_python_command(version: str) -> str:
    quoted_version = shlex.quote(version)
    return (
        "set -eu; "
        "export UV_INSTALL_DIR=/usr/local/bin; "
        "curl -LsSf https://astral.sh/uv/install.sh | sh; "
        f"uv python install {quoted_version}; "
        f'python_path="$(uv python find {quoted_version})"; '
        'ln -sf "$python_path" /usr/local/bin/python; '
        'ln -sf "$python_path" /usr/local/bin/python3'
    )


def _install_storage_fuse_command(provider: StorageBindingProvider) -> str:
    if provider is not StorageBindingProvider.GCS:
        raise PreparedRuntimeBuildFailure(
            f"Storage binding provider {provider.value!r} is not supported for E2B FUSE mounts yet."
        )
    return (
        "set -eu; "
        "apt-get update; "
        "apt-get install -y --no-install-recommends ca-certificates curl gnupg fuse; "
        "curl -fsSL https://packages.cloud.google.com/apt/doc/apt-key.gpg "
        "| gpg --dearmor -o /usr/share/keyrings/cloud.google.gpg; "
        "echo 'deb [signed-by=/usr/share/keyrings/cloud.google.gpg] https://packages.cloud.google.com/apt gcsfuse-bookworm main' "
        "> /etc/apt/sources.list.d/gcsfuse.list; "
        "apt-get update; "
        "apt-get install -y --no-install-recommends gcsfuse; "
        "grep -qxF user_allow_other /etc/fuse.conf || echo user_allow_other >> /etc/fuse.conf; "
        "rm -rf /var/lib/apt/lists/*"
    )


def _setup_script_command(script: str) -> str:
    script_path = shlex.quote(_DEFAULT_BUNDLE_DEST + "/" + script)
    return f"set -eu; chmod +x {script_path}; {script_path}"


def _managed_pi_install_command() -> str:
    return _managed_pi_install_shell(
        f"{_DEFAULT_BUNDLE_DEST}/.dari/pi-runtime-packages"
    )


def _managed_typescript_install_command() -> str:
    return (
        "set -eu; "
        "if ! command -v node >/dev/null 2>&1; then "
        f"echo '{_MANAGED_TYPESCRIPT_RUNTIME_ERROR_PREFIX} final runtime image must provide node to run managed TypeScript tools.' >&2; "
        "exit 1; "
        "fi; "
        "if node --experimental-strip-types -e '' >/dev/null 2>&1; then "
        "exit 0; "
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


def _write_augmented_dockerfile(
    *,
    bundle_root: Path,
    dockerfile_path: str,
    managed_tool_runtimes: tuple[str, ...],
    install_pi_runtime: bool,
    storage_fuse_provider: StorageBindingProvider | None = None,
) -> str:
    dockerfile = bundle_root / dockerfile_path
    original = dockerfile.read_text(encoding="utf-8")
    augmented = dockerfile.with_name(_AUGMENTED_DOCKERFILE_NAME)
    managed_blocks = []
    if _MANAGED_TYPESCRIPT_RUNTIME in managed_tool_runtimes:
        managed_blocks.append(_build_managed_typescript_runtime_block())
    if install_pi_runtime:
        managed_blocks.append(_build_managed_pi_runtime_block())
    if storage_fuse_provider is not None:
        managed_blocks.append(
            "RUN "
            + _install_storage_fuse_command(storage_fuse_provider).replace(
                "; ", "; \\\n    "
            )
        )
    managed_block = "\n".join(managed_blocks)
    augmented.write_text(
        (
            original
            + ("\n" if not original.endswith("\n") else "")
            + "\n# Agent Host managed runtime support\n"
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
        "    if node --experimental-strip-types -e '' >/dev/null 2>&1; then \\\n"
        "        exit 0; \\\n"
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
        f"COPY {_PI_RUNTIME_PACKAGES_BUNDLE_DIR.as_posix()} /tmp/dari-pi-runtime-packages\n"
        "RUN "
        + _managed_pi_install_shell("/tmp/dari-pi-runtime-packages").replace(
            "; ", "; \\\n    "
        )
        + "\n"
    )


def _managed_pi_install_shell(package_dir: str) -> str:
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
        f"test -n \"$(find {package_dir} -name '*.tgz' -type f -print -quit)\"; "
        "rm -rf /opt/dari-pi-sdk; "
        "mkdir -p /opt/dari-pi-sdk; "
        "cd /opt/dari-pi-sdk; "
        "npm init -y >/dev/null; "
        f"if ! npm install --ignore-scripts --no-fund --no-audit --loglevel=error --no-save {package_dir}/*.tgz; then "
        f"echo '{_MANAGED_PI_RUNTIME_ERROR_PREFIX} failed to install vendored Pi packages.' >&2; "
        "exit 1; "
        "fi"
    )


def _copy_pi_runtime_packages(bundle_root: Path) -> None:
    package_files = sorted(_PI_RUNTIME_PACKAGES_SOURCE_DIR.glob("*.tgz"))
    if not package_files:
        raise PreparedRuntimeBuildPlatformError(
            "Pi runtime package tarballs are missing from API image."
        )
    destination = bundle_root / _PI_RUNTIME_PACKAGES_BUNDLE_DIR
    destination.mkdir(parents=True, exist_ok=True)
    for package_file in package_files:
        shutil.copy2(package_file, destination / package_file.name)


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
