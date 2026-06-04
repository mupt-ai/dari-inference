from __future__ import annotations

import pytest

from agent_host.contracts import ManifestHarness
from agent_host.domain import ExecutionBackendProvider
from agent_host.execution.runtime import (
    PreparedRuntimeBuildFailure,
    PreparedRuntimeBuildRequest,
    PreparedRuntimeBuilderRegistry,
    PreparedRuntimeCleanupRequest,
    build_runtime_install_plan,
)


@pytest.mark.asyncio
async def test_prepared_runtime_builder_registry_rejects_missing_provider() -> None:
    registry = PreparedRuntimeBuilderRegistry({})
    request = PreparedRuntimeBuildRequest(
        version_id="ver_ABC123",
        source_archive_bytes=b"archive",
        dockerfile_path=None,
        provider=ExecutionBackendProvider.E2B,
        provider_api_key="sk-test",
    )

    with pytest.raises(PreparedRuntimeBuildFailure, match="not supported"):
        await registry.build_prepared_runtime(request)
    with pytest.raises(PreparedRuntimeBuildFailure, match="not supported"):
        await registry.delete_prepared_runtime(
            PreparedRuntimeCleanupRequest(
                provider=ExecutionBackendProvider.E2B,
                prepared_ref="dari-abc123-manifest-e2b",
                provider_api_key="sk-test",
            )
        )


def test_build_runtime_install_plan_uses_registered_managed_plan() -> None:
    plan = build_runtime_install_plan(
        ManifestHarness(kind="pi", protocol="dari-runtime-v1")
    )

    assert plan.install_pi_runtime


def test_build_runtime_install_plan_rejects_incomplete_custom_runtime_server() -> None:
    with pytest.raises(PreparedRuntimeBuildFailure, match="customRuntimeServer"):
        build_runtime_install_plan(
            ManifestHarness(kind="customRuntimeServer", protocol="dari-runtime-v1")
        )
