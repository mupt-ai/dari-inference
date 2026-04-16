"""Provider-prepared runtime helpers for published versions."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import re
from typing import Any, Protocol

from agent_host.domain import ExecutionBackendProvider

_PREPARED_REF_SANITIZER = re.compile(r"[^a-z0-9-]+")
_MANIFEST_SANDBOX_PREPARED_RUNTIME_KEY = "manifest_sandbox_prepared_runtime"


@dataclass(frozen=True, slots=True)
class PreparedRuntimeBuildRequest:
    """Inputs required to prepare one provider runtime from a built image."""

    version_id: str
    runtime_image_ref: str | None = None
    source_archive_bytes: bytes | None = None
    dockerfile_path: str | None = None
    execution_backend_id: str | None = None
    provider: ExecutionBackendProvider | None = None
    provider_api_key: str | None = None


@dataclass(frozen=True, slots=True)
class PreparedRuntimeBuildResult:
    """Resolved provider-specific runtime ref for one version/backend pair."""

    provider: ExecutionBackendProvider
    prepared_ref: str
    metadata_json: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class ManifestSandboxPreparedRuntimeMetadata:
    """Persisted manifest-backed sandbox launch metadata."""

    provider: ExecutionBackendProvider
    template_id: str


@dataclass(frozen=True, slots=True)
class PreparedRuntimeCleanupRequest:
    """Inputs required to best-effort clean up one prepared runtime ref."""

    provider: ExecutionBackendProvider
    prepared_ref: str
    execution_backend_id: str | None = None
    provider_api_key: str | None = None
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
        self._results: dict[str, PreparedRuntimeBuildResult] = {}
        self._deleted_refs: set[str] = set()

    async def build_prepared_runtime(
        self,
        request: PreparedRuntimeBuildRequest,
    ) -> PreparedRuntimeBuildResult:
        prepared_ref = build_prepared_runtime_ref(
            version_id=request.version_id,
            execution_backend_id=request.execution_backend_id,
            provider=request.provider,
        )
        result = PreparedRuntimeBuildResult(
            provider=ExecutionBackendProvider.E2B,
            prepared_ref=prepared_ref,
            metadata_json=_build_in_memory_metadata(request, prepared_ref),
        )
        self._results[prepared_ref] = result
        return result

    async def delete_prepared_runtime(
        self,
        request: PreparedRuntimeCleanupRequest,
    ) -> None:
        self._deleted_refs.add(request.prepared_ref)

    def get_result(
        self,
        *,
        version_id: str,
        execution_backend_id: str | None,
        provider: ExecutionBackendProvider | None = None,
    ) -> PreparedRuntimeBuildResult | None:
        """Return one stored prepared runtime result for tests."""
        return self._results.get(
            build_prepared_runtime_ref(
                version_id=version_id,
                execution_backend_id=execution_backend_id,
                provider=provider,
            )
        )

    def was_deleted(
        self,
        *,
        prepared_ref: str,
        execution_backend_id: str | None = None,
        provider: ExecutionBackendProvider | None = None,
    ) -> bool:
        """Return whether one prepared runtime delete was requested."""
        del execution_backend_id, provider
        return prepared_ref in self._deleted_refs


def build_prepared_runtime_ref(
    *,
    version_id: str,
    execution_backend_id: str | None,
    provider: ExecutionBackendProvider | None = None,
) -> str:
    """Return a deterministic internal ref used to address one prepared runtime."""
    raw_parts = ["dari", version_id.removeprefix("ver_")]
    if execution_backend_id is not None:
        raw_parts.append(execution_backend_id.removeprefix("execb_"))
    else:
        if provider is None:
            raise ValueError(
                "provider is required when execution_backend_id is omitted."
            )
        raw_parts.extend(["manifest", provider.value])
    raw = "-".join(raw_parts).lower()
    return _PREPARED_REF_SANITIZER.sub("-", raw).strip("-")


def merge_manifest_sandbox_prepared_runtime_metadata(
    runtime_metadata: dict[str, Any] | None,
    *,
    prepared_runtime: PreparedRuntimeBuildResult,
) -> dict[str, Any]:
    merged = {} if runtime_metadata is None else deepcopy(runtime_metadata)
    agent_host = _ensure_agent_host_metadata_object(merged)
    template_id = _extract_template_id(prepared_runtime.metadata_json)
    if template_id is None:
        raise RuntimeError(
            "Manifest sandbox publish requires prepared runtime metadata.template_id."
        )
    agent_host[_MANIFEST_SANDBOX_PREPARED_RUNTIME_KEY] = {
        "provider": prepared_runtime.provider.value,
        "template_id": template_id,
    }
    return merged


def clear_manifest_sandbox_prepared_runtime_metadata(
    runtime_metadata: dict[str, Any] | None,
) -> dict[str, Any]:
    merged = {} if runtime_metadata is None else deepcopy(runtime_metadata)
    raw_agent_host = merged.get("agent_host")
    if not isinstance(raw_agent_host, dict):
        return merged
    raw_agent_host.pop(_MANIFEST_SANDBOX_PREPARED_RUNTIME_KEY, None)
    return merged


def extract_manifest_sandbox_prepared_runtime_metadata(
    runtime_metadata: dict[str, Any] | None,
) -> ManifestSandboxPreparedRuntimeMetadata | None:
    if not isinstance(runtime_metadata, dict):
        return None
    raw_agent_host = runtime_metadata.get("agent_host")
    if not isinstance(raw_agent_host, dict):
        return None
    raw_prepared_runtime = raw_agent_host.get(_MANIFEST_SANDBOX_PREPARED_RUNTIME_KEY)
    if raw_prepared_runtime is None:
        return None
    if not isinstance(raw_prepared_runtime, dict):
        raise RuntimeError(
            "runtime_metadata.agent_host.manifest_sandbox_prepared_runtime must be an object."
        )
    raw_provider = raw_prepared_runtime.get("provider")
    if not isinstance(raw_provider, str) or not raw_provider.strip():
        raise RuntimeError(
            "runtime_metadata.agent_host.manifest_sandbox_prepared_runtime.provider must be a non-empty string."
        )
    try:
        provider = ExecutionBackendProvider(raw_provider)
    except ValueError as exc:
        raise RuntimeError(
            "runtime_metadata.agent_host.manifest_sandbox_prepared_runtime.provider was invalid."
        ) from exc
    raw_template_id = raw_prepared_runtime.get("template_id")
    if not isinstance(raw_template_id, str) or not raw_template_id.strip():
        raise RuntimeError(
            "runtime_metadata.agent_host.manifest_sandbox_prepared_runtime.template_id must be a non-empty string."
        )
    return ManifestSandboxPreparedRuntimeMetadata(
        provider=provider,
        template_id=raw_template_id,
    )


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


def _build_prepared_runtime_target_key(request: PreparedRuntimeBuildRequest) -> str:
    if request.execution_backend_id is not None:
        return request.execution_backend_id
    if request.provider is None:
        return "manifest-unknown"
    return f"manifest-{request.provider.value}"


def _build_in_memory_metadata(
    request: PreparedRuntimeBuildRequest,
    prepared_ref: str,
) -> dict[str, Any]:
    template_id = (
        f"tpl_{request.version_id}_{_build_prepared_runtime_target_key(request)}"
    )
    if request.source_archive_bytes is not None:
        return {"template_id": template_id}
    return {
        "template_id": template_id,
        "build_id": f"memory-prepared-runtime/{request.version_id}/"
        f"{_build_prepared_runtime_target_key(request)}",
        "template_name": prepared_ref,
    }


def _ensure_agent_host_metadata_object(
    runtime_metadata: dict[str, Any],
) -> dict[str, Any]:
    raw_agent_host = runtime_metadata.get("agent_host")
    if isinstance(raw_agent_host, dict):
        return raw_agent_host
    agent_host: dict[str, Any] = {}
    runtime_metadata["agent_host"] = agent_host
    return agent_host
