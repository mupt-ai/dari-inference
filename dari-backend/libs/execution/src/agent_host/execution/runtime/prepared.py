"""Provider-prepared runtime metadata helpers for stored versions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from agent_host.domain import ExecutionBackendProvider

_MANIFEST_SANDBOX_PREPARED_RUNTIME_KEY = "manifest_sandbox_prepared_runtime"


@dataclass(frozen=True, slots=True)
class ManifestSandboxPreparedRuntimeMetadata:
    """Persisted manifest-backed sandbox launch metadata."""

    provider: ExecutionBackendProvider
    template_id: str


def extract_manifest_sandbox_prepared_runtime_metadata(
    runtime_metadata: dict[str, Any] | None,
) -> ManifestSandboxPreparedRuntimeMetadata | None:
    """Read legacy prepared-runtime metadata from stored runtime metadata."""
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
