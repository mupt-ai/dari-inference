from __future__ import annotations

from types import SimpleNamespace

import pytest

from agent_host.contracts import E2BExecutionBackendConfig
from agent_host.domain import ExecutionBackendProvider
from agent_host.execution.prepared_runtimes import (
    E2BPreparedRuntimeBuilder,
    PreparedRuntimeBuildRequest,
    PreparedRuntimeCleanupRequest,
    build_prepared_runtime_ref,
)
from agent_host.execution.execution_backends import ResolvedExecutionBackend


class FakeExecutionBackendResolver:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def resolve_backend(
        self, execution_backend_id: str
    ) -> ResolvedExecutionBackend:
        self.calls.append(execution_backend_id)
        return ResolvedExecutionBackend(
            id=execution_backend_id,
            provider=ExecutionBackendProvider.E2B,
            config=E2BExecutionBackendConfig(api_key="e2b_test_key"),
        )


def test_build_prepared_runtime_ref_is_deterministic_and_normalized() -> None:
    assert (
        build_prepared_runtime_ref(
            version_id="ver_ABC123",
            execution_backend_id="execb_DEF456",
        )
        == "dari-abc123-def456"
    )


def test_e2b_prepared_runtime_builder_rejects_invalid_registry_service_account_json() -> (
    None
):
    with pytest.raises(
        ValueError,
        match="PREPARED_RUNTIME_REGISTRY_SERVICE_ACCOUNT_JSON must be a JSON object.",
    ):
        E2BPreparedRuntimeBuilder(
            backend_resolver=FakeExecutionBackendResolver(),
            registry_service_account_json="not-json",
        )


@pytest.mark.asyncio
async def test_e2b_prepared_runtime_builder_returns_prepared_ref_and_metadata() -> None:
    resolver = FakeExecutionBackendResolver()
    observed: dict[str, object] = {}

    async def build_template(
        api_key: str,
        runtime_image_ref: str,
        registry_service_account_json: dict[str, object],
        prepared_ref: str,
    ) -> SimpleNamespace:
        observed["api_key"] = api_key
        observed["runtime_image_ref"] = runtime_image_ref
        observed["registry_service_account_json"] = registry_service_account_json
        observed["prepared_ref"] = prepared_ref
        return SimpleNamespace(
            template_id="tpl_123",
            build_id="bld_123",
            name=prepared_ref,
        )

    builder = E2BPreparedRuntimeBuilder(
        backend_resolver=resolver,
        registry_service_account_json={
            "type": "service_account",
            "client_email": "builder@test-project.iam.gserviceaccount.com",
            "private_key": "not-a-real-key",
        },
        build_template=build_template,
    )

    result = await builder.build_prepared_runtime(
        PreparedRuntimeBuildRequest(
            version_id="ver_123",
            execution_backend_id="execb_456",
            runtime_image_ref=(
                "us-central1-docker.pkg.dev/test-project/agent-host/ver_123"
                "@sha256:deadbeef"
            ),
        )
    )

    assert resolver.calls == ["execb_456"]
    assert observed == {
        "api_key": "e2b_test_key",
        "runtime_image_ref": (
            "us-central1-docker.pkg.dev/test-project/agent-host/ver_123@sha256:deadbeef"
        ),
        "registry_service_account_json": {
            "type": "service_account",
            "client_email": "builder@test-project.iam.gserviceaccount.com",
            "private_key": "not-a-real-key",
        },
        "prepared_ref": "dari-123-456",
    }
    assert result.provider is ExecutionBackendProvider.E2B
    assert result.prepared_ref == "dari-123-456"
    assert result.metadata_json == {
        "template_id": "tpl_123",
        "build_id": "bld_123",
        "template_name": "dari-123-456",
    }


@pytest.mark.asyncio
async def test_e2b_prepared_runtime_builder_delete_looks_up_template_id_when_needed() -> (
    None
):
    resolver = FakeExecutionBackendResolver()
    looked_up: list[tuple[str, str]] = []
    deleted: list[tuple[str, str]] = []

    builder = E2BPreparedRuntimeBuilder(
        backend_resolver=resolver,
        registry_service_account_json={
            "type": "service_account",
            "client_email": "builder@test-project.iam.gserviceaccount.com",
            "private_key": "not-a-real-key",
        },
        lookup_template_id=lambda api_key, alias: (
            looked_up.append((api_key, alias)) or "tpl_lookup"
        ),
        delete_template=lambda api_key, template_id: deleted.append(
            (api_key, template_id)
        ),
    )

    await builder.delete_prepared_runtime(
        PreparedRuntimeCleanupRequest(
            execution_backend_id="execb_456",
            provider=ExecutionBackendProvider.E2B,
            prepared_ref="dari-123-456",
            metadata_json=None,
        )
    )

    assert resolver.calls == ["execb_456"]
    assert looked_up == [("e2b_test_key", "dari-123-456")]
    assert deleted == [("e2b_test_key", "tpl_lookup")]
