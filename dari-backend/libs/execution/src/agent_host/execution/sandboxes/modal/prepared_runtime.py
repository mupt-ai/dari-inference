"""Modal-backed prepared runtime builder."""

from __future__ import annotations

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

import modal
from modal.exception import AuthError, InvalidError, NotFoundError

from agent_host.domain import ExecutionBackendProvider

from ...runtime.prepared import (
    PreparedRuntimeBuildFailure,
    PreparedRuntimeBuildPlatformError,
    PreparedRuntimeBuildRequest,
    PreparedRuntimeBuildResult,
    PreparedRuntimeCleanupRequest,
    build_prepared_runtime_ref,
)
from ...storage.source_snapshots import extract_source_snapshot_archive
from ..e2b.prepared_runtime import (
    _copy_pi_runtime_packages,
    _extract_managed_runtime_error,
    _write_augmented_dockerfile,
    _write_managed_base_dockerfile,
)
from .credentials import parse_modal_token_credentials
from .sandbox import _MODAL_APP_NAME


class ModalPreparedRuntimeBuilder:
    """Prepare manifest-backed Modal images from one source bundle + Dockerfile."""

    def __init__(self, *, app_name: str = _MODAL_APP_NAME) -> None:
        self._app_name = app_name

    async def build_prepared_runtime(
        self,
        request: PreparedRuntimeBuildRequest,
    ) -> PreparedRuntimeBuildResult:
        if request.provider is not ExecutionBackendProvider.MODAL:
            raise PreparedRuntimeBuildFailure(
                f"Prepared runtime provider {request.provider.value!r} is not supported by Modal."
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
            image_id = await asyncio.to_thread(
                self._build_image_from_archive_sync,
                request,
            )
        except Exception as exc:
            normalized = _normalize_build_exception(exc)
            if normalized is exc:
                raise
            raise normalized from exc
        return PreparedRuntimeBuildResult(
            provider=ExecutionBackendProvider.MODAL,
            prepared_ref=prepared_ref,
            metadata_json={"template_id": image_id, "image_id": image_id},
        )

    async def delete_prepared_runtime(
        self,
        request: PreparedRuntimeCleanupRequest,
    ) -> None:
        # Modal does not expose image deletion in the public SDK. Prepared image
        # references are durable and reused by their persisted image id.
        del request

    def _build_image_from_archive_sync(
        self,
        request: PreparedRuntimeBuildRequest,
    ) -> str:
        credentials = parse_modal_token_credentials(request.provider_api_key)
        client = modal.Client.from_credentials(
            credentials.token_id,
            credentials.token_secret,
        )
        app = modal.App.lookup(self._app_name, create_if_missing=True, client=client)
        with TemporaryDirectory(prefix="agent-host-modal-image-") as temp_dir:
            temp_root = Path(temp_dir)
            archive_path = temp_root / "bundle.tar.gz"
            archive_path.write_bytes(request.source_archive_bytes)
            bundle_root = temp_root / "bundle"
            extract_source_snapshot_archive(archive_path, bundle_root)

            if request.install_pi_runtime:
                _copy_pi_runtime_packages(bundle_root)

            dockerfile_path = self._prepare_dockerfile(request, bundle_root)
            image = modal.Image.from_dockerfile(
                str(bundle_root / dockerfile_path),
                context_dir=bundle_root,
                force_build=False,
            )
            built_image = image.build(app)
            image_id = getattr(built_image, "object_id", None)
            if not isinstance(image_id, str) or not image_id.strip():
                raise PreparedRuntimeBuildPlatformError(
                    "Prepared runtime build succeeded but did not report an image id."
                )
            return image_id.strip()

    def _prepare_dockerfile(
        self,
        request: PreparedRuntimeBuildRequest,
        bundle_root: Path,
    ) -> str:
        if request.dockerfile_path is None:
            dockerfile = _write_managed_base_dockerfile(
                bundle_root=bundle_root,
                managed_tool_runtimes=request.managed_tool_runtimes,
                install_pi_runtime=request.install_pi_runtime,
                sandbox_runtimes=request.sandbox_runtimes or {},
                apt_packages=request.apt_packages,
                setup_script=request.setup_script,
                storage_fuse_provider=request.storage_fuse_provider,
            )
            return dockerfile.relative_to(bundle_root).as_posix()
        if request.sandbox_runtimes or request.apt_packages or request.setup_script:
            raise PreparedRuntimeBuildFailure(
                "Modal sandbox.dockerfile cannot be combined with sandbox.runtimes, sandbox.packages, or sandbox.setup."
            )
        if (
            request.managed_tool_runtimes
            or request.install_pi_runtime
            or request.storage_fuse_provider is not None
        ):
            return _write_augmented_dockerfile(
                bundle_root=bundle_root,
                dockerfile_path=request.dockerfile_path,
                managed_tool_runtimes=request.managed_tool_runtimes,
                install_pi_runtime=request.install_pi_runtime,
                storage_fuse_provider=request.storage_fuse_provider,
            )
        return request.dockerfile_path


def _normalize_build_exception(exc: Exception) -> Exception:
    if isinstance(
        exc,
        (PreparedRuntimeBuildPlatformError, PreparedRuntimeBuildFailure),
    ):
        return exc
    message = str(exc) or "Prepared runtime build failed."
    managed_runtime_error = _extract_managed_runtime_error(message)
    if managed_runtime_error is not None:
        return PreparedRuntimeBuildFailure(managed_runtime_error)
    if isinstance(exc, (AuthError, InvalidError, NotFoundError, ValueError)):
        return PreparedRuntimeBuildFailure(message)
    return PreparedRuntimeBuildPlatformError(message)
