"""Runtime image build helpers for published versions."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from http import HTTPStatus
import logging
import re
import time
from typing import Any, Protocol
from urllib.parse import quote

from google.api_core import exceptions as google_api_exceptions

logger = logging.getLogger(__name__)

_ARTIFACT_REGISTRY_API_ROOT = "https://artifactregistry.googleapis.com/v1"
_ARTIFACT_REGISTRY_AUTH_SCOPES = ("https://www.googleapis.com/auth/cloud-platform",)
_ARTIFACT_REGISTRY_OPERATION_TIMEOUT_SECONDS = 120

_ARTIFACT_REGISTRY_REPOSITORY_PATTERN = re.compile(
    r"^(?P<location>[a-z0-9-]+)-docker\.pkg\.dev/"
    r"(?P<project_id>[^/]+)/(?P<repository>[^/]+)$"
)
_ARTIFACT_REGISTRY_IMAGE_REF_PATTERN = re.compile(
    r"^(?P<location>[a-z0-9-]+)-docker\.pkg\.dev/"
    r"(?P<project_id>[^/]+)/(?P<repository>[^/]+)/(?P<package>[^@]+)"
    r"@(?P<digest>sha256:[0-9a-f]{64})$"
)


@dataclass(frozen=True, slots=True)
class RuntimeImageBuildRequest:
    """Inputs required to build one version runtime image."""

    version_id: str
    source_snapshot_id: str
    source_bucket: str
    source_object_key: str
    source_archive_sha256: str
    dockerfile_path: str


@dataclass(frozen=True, slots=True)
class RuntimeImageBuildResult:
    """Resolved immutable runtime image identity for one built version."""

    runtime_image_ref: str
    runtime_image_digest: str
    build_name: str | None = None
    build_log_url: str | None = None


@dataclass(frozen=True, slots=True)
class RuntimeImageCleanupRequest:
    """Inputs required to best-effort delete one built runtime image."""

    runtime_image_ref: str


class RuntimeImageBuilder(Protocol):
    """Build and return one immutable runtime image for a published version."""

    async def build_runtime_image(
        self,
        request: RuntimeImageBuildRequest,
    ) -> RuntimeImageBuildResult:
        """Build and push one runtime image, then return its immutable identity."""

    async def delete_runtime_image(
        self,
        request: RuntimeImageCleanupRequest,
    ) -> None:
        """Best-effort delete one previously built runtime image."""


class RuntimeImageBuildFailure(RuntimeError):
    """Raised when a user-supplied Docker build cannot complete successfully."""

    def __init__(
        self,
        message: str,
        *,
        build_name: str | None = None,
        build_log_url: str | None = None,
    ) -> None:
        super().__init__(message)
        self.build_name = build_name
        self.build_log_url = build_log_url


class RuntimeImageBuildPlatformError(RuntimeError):
    """Raised when the platform cannot submit or complete a runtime image build."""


class RuntimeImageCleanupError(RuntimeError):
    """Raised when the platform cannot clean up a built runtime image."""


class InMemoryRuntimeImageBuilder:
    """Deterministic test-only image builder."""

    def __init__(
        self,
        *,
        repository_url: str = "us-central1-docker.pkg.dev/test-project/agent-host",
    ) -> None:
        self._repository_url = repository_url.rstrip("/")
        self._results: dict[str, RuntimeImageBuildResult] = {}
        self._deleted_runtime_image_refs: set[str] = set()

    async def build_runtime_image(
        self,
        request: RuntimeImageBuildRequest,
    ) -> RuntimeImageBuildResult:
        digest = f"sha256:{request.source_archive_sha256}"
        image_tag = f"{self._repository_url}/{request.version_id}"
        result = RuntimeImageBuildResult(
            runtime_image_ref=f"{image_tag}@{digest}",
            runtime_image_digest=digest,
            build_name=f"memory-builds/{request.version_id}",
            build_log_url=None,
        )
        self._results[request.version_id] = result
        return result

    async def delete_runtime_image(
        self,
        request: RuntimeImageCleanupRequest,
    ) -> None:
        self._deleted_runtime_image_refs.add(request.runtime_image_ref)

    def get_result(self, version_id: str) -> RuntimeImageBuildResult | None:
        """Return the stored build result for one test version."""
        return self._results.get(version_id)

    def was_deleted(self, *, runtime_image_ref: str) -> bool:
        """Return whether one runtime image delete was requested."""
        return runtime_image_ref in self._deleted_runtime_image_refs


class CloudBuildRuntimeImageBuilder:
    """Build runtime images from source snapshots with Google Cloud Build."""

    def __init__(
        self,
        *,
        repository_url: str,
        build_service_account_email: str,
        build_timeout_seconds: int = 1800,
        client: Any | None = None,
        http_session: Any | None = None,
    ) -> None:
        repository_match = _ARTIFACT_REGISTRY_REPOSITORY_PATTERN.match(
            repository_url.rstrip("/")
        )
        if repository_match is None:
            raise ValueError(
                "RUNTIME_IMAGE_REPOSITORY_URL must look like "
                "'<location>-docker.pkg.dev/<project>/<repository>'."
            )
        if not build_service_account_email.strip():
            raise ValueError(
                "RUNTIME_IMAGE_BUILD_SERVICE_ACCOUNT_EMAIL must be non-empty."
            )
        if build_timeout_seconds <= 0:
            raise ValueError("RUNTIME_IMAGE_BUILD_TIMEOUT_SECONDS must be positive.")

        self._repository_url = repository_url.rstrip("/")
        self._build_service_account_email = build_service_account_email.strip()
        self._build_timeout_seconds = build_timeout_seconds
        self._location = repository_match.group("location")
        self._project_id = repository_match.group("project_id")
        self._client = client
        self._http_session = http_session

    async def build_runtime_image(
        self,
        request: RuntimeImageBuildRequest,
    ) -> RuntimeImageBuildResult:
        try:
            return await asyncio.to_thread(self._build_runtime_image_sync, request)
        except RuntimeImageBuildFailure:
            raise
        except google_api_exceptions.GoogleAPICallError as exc:
            raise RuntimeImageBuildPlatformError(
                "Runtime image build could not be submitted to Cloud Build."
            ) from exc
        except google_api_exceptions.RetryError as exc:
            raise RuntimeImageBuildPlatformError(
                "Runtime image build did not reach a terminal state."
            ) from exc

    async def delete_runtime_image(
        self,
        request: RuntimeImageCleanupRequest,
    ) -> None:
        try:
            await asyncio.to_thread(self._delete_runtime_image_sync, request)
        except RuntimeImageCleanupError:
            raise
        except google_api_exceptions.GoogleAPICallError as exc:
            raise RuntimeImageCleanupError(
                "Runtime image cleanup could not reach Artifact Registry."
            ) from exc

    def _build_runtime_image_sync(
        self,
        request: RuntimeImageBuildRequest,
    ) -> RuntimeImageBuildResult:
        from google.cloud.devtools import cloudbuild_v1
        from google.protobuf.duration_pb2 import Duration

        client = self._get_client()
        image_tag = f"{self._repository_url}/{request.version_id}"
        build = cloudbuild_v1.Build(
            source=cloudbuild_v1.Source(
                storage_source=cloudbuild_v1.StorageSource(
                    bucket=request.source_bucket,
                    object_=request.source_object_key,
                )
            ),
            steps=[
                cloudbuild_v1.BuildStep(
                    name="gcr.io/cloud-builders/docker",
                    args=[
                        "build",
                        "--file",
                        request.dockerfile_path,
                        "--tag",
                        image_tag,
                        ".",
                    ],
                )
            ],
            images=[image_tag],
            timeout=Duration(seconds=self._build_timeout_seconds),
            options=cloudbuild_v1.BuildOptions(
                logging=cloudbuild_v1.BuildOptions.LoggingMode.CLOUD_LOGGING_ONLY
            ),
            service_account=(
                f"projects/{self._project_id}/serviceAccounts/"
                f"{self._build_service_account_email}"
            ),
            tags=[
                "agent-host",
                "runtime-image",
                f"version-{request.version_id}",
                f"snapshot-{request.source_snapshot_id}",
            ],
        )
        operation = client.create_build(
            project_id=self._project_id,
            build=build,
        )
        completed = operation.result(timeout=self._build_timeout_seconds + 60)

        status = completed.status
        if status == cloudbuild_v1.Build.Status.SUCCESS:
            digest = self._extract_digest(completed, image_tag)
            return RuntimeImageBuildResult(
                runtime_image_ref=f"{image_tag}@{digest}",
                runtime_image_digest=digest,
                build_name=completed.name or None,
                build_log_url=completed.log_url or None,
            )

        detail = self._build_failure_detail(completed)
        if status in {
            cloudbuild_v1.Build.Status.FAILURE,
            cloudbuild_v1.Build.Status.TIMEOUT,
        }:
            raise RuntimeImageBuildFailure(
                detail,
                build_name=completed.name or None,
                build_log_url=completed.log_url or None,
            )
        raise RuntimeImageBuildPlatformError(detail)

    def _get_client(self) -> Any:
        if self._client is None:
            from google.cloud.devtools import cloudbuild_v1

            self._client = cloudbuild_v1.CloudBuildClient()
        return self._client

    def _get_http_session(self) -> Any:
        if self._http_session is None:
            import google.auth
            from google.auth.transport.requests import AuthorizedSession

            credentials, _ = google.auth.default(scopes=_ARTIFACT_REGISTRY_AUTH_SCOPES)
            self._http_session = AuthorizedSession(credentials)
        return self._http_session

    def _delete_runtime_image_sync(
        self,
        request: RuntimeImageCleanupRequest,
    ) -> None:
        image_identity = _parse_artifact_registry_image_ref(request.runtime_image_ref)
        # Each publish tags a unique Artifact Registry package at `<repo>/<version_id>`,
        # so deleting the package is the cleanest way to remove the digest and any
        # attached tags from a failed publish without juggling version/tag state.
        package_name = quote(image_identity.package, safe="")
        package_url = (
            f"{_ARTIFACT_REGISTRY_API_ROOT}/projects/{image_identity.project_id}"
            f"/locations/{image_identity.location}/repositories/"
            f"{image_identity.repository}/packages/{package_name}"
        )
        response = self._get_http_session().delete(
            package_url,
            timeout=_ARTIFACT_REGISTRY_OPERATION_TIMEOUT_SECONDS,
        )
        if response.status_code == HTTPStatus.NOT_FOUND:
            return
        if response.status_code == HTTPStatus.NO_CONTENT:
            return
        if response.status_code not in {HTTPStatus.OK, HTTPStatus.ACCEPTED}:
            raise RuntimeImageCleanupError(
                "Runtime image cleanup failed to delete the Artifact Registry package."
            )

        operation_name = _extract_operation_name(response)
        self._wait_for_delete_operation(operation_name)

    def _wait_for_delete_operation(self, operation_name: str) -> None:
        operation_url = f"{_ARTIFACT_REGISTRY_API_ROOT}/{operation_name.lstrip('/')}"
        deadline = time.monotonic() + _ARTIFACT_REGISTRY_OPERATION_TIMEOUT_SECONDS
        session = self._get_http_session()

        while True:
            response = session.get(
                operation_url,
                timeout=_ARTIFACT_REGISTRY_OPERATION_TIMEOUT_SECONDS,
            )
            if response.status_code == HTTPStatus.NOT_FOUND:
                raise RuntimeImageCleanupError(
                    "Runtime image cleanup operation could not be found."
                )
            if response.status_code != HTTPStatus.OK:
                raise RuntimeImageCleanupError(
                    "Runtime image cleanup could not confirm Artifact Registry deletion."
                )

            payload = _decode_json_body(response)
            if payload.get("done") is True:
                error_payload = payload.get("error")
                if isinstance(error_payload, dict):
                    message = error_payload.get("message")
                    if isinstance(message, str) and message.strip():
                        raise RuntimeImageCleanupError(message.strip())
                    raise RuntimeImageCleanupError(
                        "Runtime image cleanup operation failed."
                    )
                return

            if time.monotonic() >= deadline:
                raise RuntimeImageCleanupError(
                    "Runtime image cleanup did not reach a terminal state."
                )
            time.sleep(1)

    @staticmethod
    def _extract_digest(completed: Any, image_tag: str) -> str:
        images = list(getattr(getattr(completed, "results", None), "images", ()))
        for image in images:
            if getattr(image, "name", "") == image_tag and getattr(image, "digest", ""):
                return str(image.digest)
        for image in images:
            if getattr(image, "digest", ""):
                return str(image.digest)
        raise RuntimeImageBuildPlatformError(
            "Runtime image build succeeded but did not report a pushed image digest."
        )

    @staticmethod
    def _build_failure_detail(completed: Any) -> str:
        status_detail = getattr(completed, "status_detail", "") or ""
        failure_info = getattr(completed, "failure_info", None)
        failure_type = getattr(getattr(failure_info, "type", None), "name", None)
        base = status_detail.strip() or "Runtime image build failed."
        if failure_type and failure_type != "FAILURE_TYPE_UNSPECIFIED":
            base = f"{base} ({failure_type})"
        log_url = getattr(completed, "log_url", "") or ""
        if log_url:
            return f"{base} See build logs: {log_url}"
        return base


@dataclass(frozen=True, slots=True)
class _ArtifactRegistryImageIdentity:
    location: str
    project_id: str
    repository: str
    package: str
    digest: str


def _parse_artifact_registry_image_ref(
    runtime_image_ref: str,
) -> _ArtifactRegistryImageIdentity:
    match = _ARTIFACT_REGISTRY_IMAGE_REF_PATTERN.match(runtime_image_ref.strip())
    if match is None:
        raise RuntimeImageCleanupError(
            "Runtime image cleanup requires a digest-pinned Artifact Registry image ref."
        )
    return _ArtifactRegistryImageIdentity(
        location=match.group("location"),
        project_id=match.group("project_id"),
        repository=match.group("repository"),
        package=match.group("package"),
        digest=match.group("digest"),
    )


def _extract_operation_name(response: Any) -> str:
    payload = _decode_json_body(response)
    operation_name = payload.get("name")
    if isinstance(operation_name, str) and operation_name.strip():
        return operation_name.strip()
    raise RuntimeImageCleanupError(
        "Artifact Registry did not return an operation name during runtime image cleanup."
    )


def _decode_json_body(response: Any) -> dict[str, Any]:
    try:
        payload = response.json()
    except ValueError as exc:
        raise RuntimeImageCleanupError(
            "Artifact Registry returned an invalid JSON response during runtime image cleanup."
        ) from exc
    if not isinstance(payload, dict):
        raise RuntimeImageCleanupError(
            "Artifact Registry returned an unexpected response during runtime image cleanup."
        )
    return payload
