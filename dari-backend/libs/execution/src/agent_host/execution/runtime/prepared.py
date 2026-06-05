"""Provider-prepared runtime helpers for published versions."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import re
from typing import Any, Protocol

from agent_host.contracts import ManifestHarness
from agent_host.contracts.harnesses import get_harness_definition
from agent_host.domain import ExecutionBackendProvider, StorageBindingProvider

_PREPARED_REF_SANITIZER = re.compile(r"[^a-z0-9-]+")
_MANIFEST_SANDBOX_PREPARED_RUNTIME_KEY = "manifest_sandbox_prepared_runtime"


@dataclass(frozen=True, slots=True)
class PreparedRuntimeBuildRequest:
    """Inputs required to prepare one provider runtime from a source bundle."""

    version_id: str
    source_archive_bytes: bytes
    dockerfile_path: str | None
    provider: ExecutionBackendProvider
    provider_api_key: str
    managed_tool_runtimes: tuple[str, ...] = ()
    install_pi_runtime: bool = False
    sandbox_runtimes: dict[str, str] | None = None
    apt_packages: tuple[str, ...] = ()
    setup_script: str | None = None
    cpu_count: int | None = None
    memory_mb: int | None = None
    storage_fuse_provider: StorageBindingProvider | None = None


@dataclass(frozen=True, slots=True)
class PreparedRuntimeBuildResult:
    """Resolved provider-specific runtime ref for one published version."""

    provider: ExecutionBackendProvider
    prepared_ref: str
    metadata_json: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class RuntimeInstallPlan:
    """Runtime preparation decisions derived from a manifest harness."""

    install_pi_runtime: bool = False
    managed_tool_runtimes: tuple[str, ...] = ()


_MANAGED_RUNTIME_INSTALL_PLANS: dict[str, RuntimeInstallPlan] = {
    "pi": RuntimeInstallPlan(install_pi_runtime=True),
}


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
    provider_api_key: str
    metadata_json: dict[str, Any] | None = None


class PreparedRuntimeBuilder(Protocol):
    """Create and optionally clean up provider-prepared runtime refs."""

    async def build_prepared_runtime(
        self,
        request: PreparedRuntimeBuildRequest,
    ) -> PreparedRuntimeBuildResult:
        """Prepare one provider runtime ref from a manifest source bundle."""
        ...

    async def delete_prepared_runtime(
        self,
        request: PreparedRuntimeCleanupRequest,
    ) -> None:
        """Best-effort delete one previously prepared runtime ref."""
        ...


class PreparedRuntimeBuildFailure(RuntimeError):
    """Raised when provider runtime preparation fails for user-actionable reasons."""


class PreparedRuntimeBuildPlatformError(RuntimeError):
    """Raised when the platform cannot complete provider runtime preparation."""


class PreparedRuntimeBuilderRegistry:
    """Dispatch prepared-runtime operations to provider-specific builders."""

    def __init__(
        self, builders: dict[ExecutionBackendProvider, PreparedRuntimeBuilder]
    ):
        self._builders = dict(builders)

    async def build_prepared_runtime(
        self,
        request: PreparedRuntimeBuildRequest,
    ) -> PreparedRuntimeBuildResult:
        return await self._get_builder(request.provider).build_prepared_runtime(request)

    async def delete_prepared_runtime(
        self,
        request: PreparedRuntimeCleanupRequest,
    ) -> None:
        return await self._get_builder(request.provider).delete_prepared_runtime(
            request
        )

    def _get_builder(
        self, provider: ExecutionBackendProvider
    ) -> PreparedRuntimeBuilder:
        builder = self._builders.get(provider)
        if builder is None:
            raise PreparedRuntimeBuildFailure(
                f"Prepared runtime provider {provider.value!r} is not supported yet."
            )
        return builder


def build_runtime_install_plan(harness: ManifestHarness) -> RuntimeInstallPlan:
    """Return provider-runtime install requirements for one harness."""
    definition = get_harness_definition(harness.kind)
    if definition is None:
        raise PreparedRuntimeBuildFailure(
            f"Runtime harness {harness.kind!r} is not supported."
        )
    if definition.requires_custom_runtime_server:
        if harness.custom_runtime_server is None:
            raise PreparedRuntimeBuildFailure(
                f"{harness.kind} harness requires harness.customRuntimeServer."
            )
        return RuntimeInstallPlan()
    install_plan = _MANAGED_RUNTIME_INSTALL_PLANS.get(harness.kind)
    if install_plan is None:
        raise PreparedRuntimeBuildFailure(
            f"Runtime harness {harness.kind!r} has no install plan."
        )
    return install_plan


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
            provider=request.provider,
        )
        result = PreparedRuntimeBuildResult(
            provider=request.provider,
            prepared_ref=prepared_ref,
            metadata_json={
                "template_id": (
                    f"tpl_{request.version_id}_manifest-{request.provider.value}"
                ),
            },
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
        provider: ExecutionBackendProvider,
    ) -> PreparedRuntimeBuildResult | None:
        """Return one stored prepared runtime result for tests."""
        return self._results.get(
            build_prepared_runtime_ref(
                version_id=version_id,
                provider=provider,
            )
        )

    def was_deleted(self, *, prepared_ref: str) -> bool:
        """Return whether one prepared runtime delete was requested."""
        return prepared_ref in self._deleted_refs


def build_prepared_runtime_ref(
    *,
    version_id: str,
    provider: ExecutionBackendProvider,
) -> str:
    """Return a deterministic internal ref used to address one prepared runtime."""
    raw = "-".join(
        ["dari", version_id.removeprefix("ver_"), "manifest", provider.value]
    ).lower()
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


def _extract_template_id(metadata_json: dict[str, Any] | None) -> str | None:
    if not isinstance(metadata_json, dict):
        return None
    raw_template_id = metadata_json.get("template_id")
    if not isinstance(raw_template_id, str) or not raw_template_id.strip():
        return None
    return raw_template_id


def _ensure_agent_host_metadata_object(
    runtime_metadata: dict[str, Any],
) -> dict[str, Any]:
    raw_agent_host = runtime_metadata.get("agent_host")
    if isinstance(raw_agent_host, dict):
        return raw_agent_host
    agent_host: dict[str, Any] = {}
    runtime_metadata["agent_host"] = agent_host
    return agent_host
