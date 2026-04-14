from __future__ import annotations

from http import HTTPStatus
from types import SimpleNamespace

import pytest

from agent_host.contracts import E2BExecutionBackendConfig
from agent_host.domain import ExecutionBackendProvider
from agent_host.execution.prepared_runtimes import (
    E2BPreparedRuntimeBuilder,
    PreparedRuntimeBuildPlatformError,
    PreparedRuntimeBuildRequest,
    PreparedRuntimeCleanupRequest,
    build_prepared_runtime_ref,
    resolve_prepared_runtime_launch_ref,
)
from agent_host.execution.execution_backends import ResolvedExecutionBackend
from e2b.api.client.models.template_alias_response import TemplateAliasResponse
from e2b.api.client.types import Response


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


def test_resolve_prepared_runtime_launch_ref_uses_build_id_for_e2b() -> None:
    assert (
        resolve_prepared_runtime_launch_ref(
            provider=ExecutionBackendProvider.E2B,
            prepared_ref="dari-123-456",
            metadata_json={"template_id": "tpl_123", "build_id": "bld_123"},
        )
        == "dari-123-456:bld_123"
    )


def test_resolve_prepared_runtime_launch_ref_returns_prepared_ref_for_other_providers() -> (
    None
):
    assert (
        resolve_prepared_runtime_launch_ref(
            provider=ExecutionBackendProvider.MODAL,
            prepared_ref="image_123",
            metadata_json={"build_id": "unused"},
        )
        == "image_123"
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
        lookup_template_id=lambda api_key, alias: (
            observed.update(
                {
                    "lookup_api_key": api_key,
                    "lookup_alias": alias,
                }
            )
            or "tpl_123"
        ),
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
        "lookup_api_key": "e2b_test_key",
        "lookup_alias": "dari-123-456",
    }
    assert result.provider is ExecutionBackendProvider.E2B
    assert result.prepared_ref == "dari-123-456"
    assert result.metadata_json == {
        "template_id": "tpl_123",
        "build_id": "bld_123",
        "template_name": "dari-123-456",
    }


@pytest.mark.asyncio
async def test_e2b_prepared_runtime_builder_waits_for_template_alias_resolution() -> (
    None
):
    resolver = FakeExecutionBackendResolver()
    alias_lookups: list[tuple[str, str]] = []
    lookup_results = iter([None, "tpl_ready"])

    async def build_template(
        _api_key: str,
        _runtime_image_ref: str,
        _registry_service_account_json: dict[str, object],
        prepared_ref: str,
    ) -> SimpleNamespace:
        return SimpleNamespace(
            template_id="tpl_build",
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
        lookup_template_id=lambda api_key, alias: (
            alias_lookups.append((api_key, alias)) or next(lookup_results)
        ),
        template_alias_lookup_timeout_seconds=1,
        template_alias_lookup_poll_interval_seconds=0,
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

    assert alias_lookups == [
        ("e2b_test_key", "dari-123-456"),
        ("e2b_test_key", "dari-123-456"),
    ]
    assert result.metadata_json == {
        "template_id": "tpl_ready",
        "build_id": "bld_123",
        "template_name": "dari-123-456",
    }


@pytest.mark.asyncio
async def test_e2b_prepared_runtime_builder_fails_when_build_id_is_missing() -> None:
    resolver = FakeExecutionBackendResolver()

    async def build_template(
        _api_key: str,
        _runtime_image_ref: str,
        _registry_service_account_json: dict[str, object],
        prepared_ref: str,
    ) -> SimpleNamespace:
        return SimpleNamespace(
            template_id="tpl_build",
            build_id=None,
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
        lookup_template_id=lambda _api_key, _alias: "tpl_ready",
    )

    with pytest.raises(
        PreparedRuntimeBuildPlatformError,
        match="did not report a build_id",
    ):
        await builder.build_prepared_runtime(
            PreparedRuntimeBuildRequest(
                version_id="ver_123",
                execution_backend_id="execb_456",
                runtime_image_ref=(
                    "us-central1-docker.pkg.dev/test-project/agent-host/ver_123"
                    "@sha256:deadbeef"
                ),
            )
        )


@pytest.mark.asyncio
async def test_e2b_prepared_runtime_builder_fails_when_alias_never_resolves() -> None:
    resolver = FakeExecutionBackendResolver()
    deleted: list[tuple[str, str]] = []

    async def build_template(
        _api_key: str,
        _runtime_image_ref: str,
        _registry_service_account_json: dict[str, object],
        prepared_ref: str,
    ) -> SimpleNamespace:
        return SimpleNamespace(
            template_id="tpl_build",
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
        lookup_template_id=lambda _api_key, _alias: None,
        delete_template=lambda api_key, template_id: deleted.append(
            (api_key, template_id)
        ),
        template_alias_lookup_timeout_seconds=0,
        template_alias_lookup_poll_interval_seconds=0,
    )

    with pytest.raises(
        PreparedRuntimeBuildPlatformError,
        match="template alias did not become resolvable",
    ):
        await builder.build_prepared_runtime(
            PreparedRuntimeBuildRequest(
                version_id="ver_123",
                execution_backend_id="execb_456",
                runtime_image_ref=(
                    "us-central1-docker.pkg.dev/test-project/agent-host/ver_123"
                    "@sha256:deadbeef"
                ),
            )
        )

    assert deleted == [("e2b_test_key", "tpl_build")]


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


@pytest.mark.asyncio
async def test_e2b_prepared_runtime_builder_lookup_uses_api_key_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resolver = FakeExecutionBackendResolver()
    deleted: list[tuple[str, str]] = []
    observed_client: dict[str, object] = {}

    class FakeApiClient:
        def __init__(self, connection, require_api_key: bool = True) -> None:
            observed_client["api_key"] = connection.api_key
            observed_client["base_url"] = connection.api_url
            observed_client["require_api_key"] = require_api_key
            self.auth_header_name = "X-API-KEY"
            self.prefix = ""
            self.token = connection.api_key

        def __enter__(self) -> FakeApiClient:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

    def lookup_alias(
        alias: str, *, client: FakeApiClient
    ) -> Response[TemplateAliasResponse]:
        observed_client["lookup_alias"] = alias
        observed_client["lookup_auth_header_name"] = client.auth_header_name
        observed_client["lookup_prefix"] = client.prefix
        observed_client["lookup_token"] = client.token
        return Response(
            status_code=HTTPStatus.OK,
            content=b"",
            headers={},
            parsed=TemplateAliasResponse(public=False, template_id="tpl_lookup"),
        )

    monkeypatch.setattr("e2b.api.ApiClient", FakeApiClient)
    monkeypatch.setattr(
        "e2b.api.client.api.templates.get_templates_aliases_alias.sync_detailed",
        lookup_alias,
    )

    builder = E2BPreparedRuntimeBuilder(
        backend_resolver=resolver,
        registry_service_account_json={
            "type": "service_account",
            "client_email": "builder@test-project.iam.gserviceaccount.com",
            "private_key": "not-a-real-key",
        },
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
    assert observed_client == {
        "api_key": "e2b_test_key",
        "base_url": "https://api.e2b.app",
        "require_api_key": True,
        "lookup_alias": "dari-123-456",
        "lookup_auth_header_name": "X-API-KEY",
        "lookup_prefix": "",
        "lookup_token": "e2b_test_key",
    }
    assert deleted == [("e2b_test_key", "tpl_lookup")]


@pytest.mark.asyncio
async def test_e2b_prepared_runtime_builder_delete_uses_api_key_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resolver = FakeExecutionBackendResolver()
    observed_delete: dict[str, object] = {}

    class FakeApiClient:
        def __init__(self, connection, require_api_key: bool = True) -> None:
            observed_delete["api_key"] = connection.api_key
            observed_delete["base_url"] = connection.api_url
            observed_delete["require_api_key"] = require_api_key
            self.auth_header_name = "X-API-KEY"
            self.prefix = ""
            self.token = connection.api_key

        def __enter__(self) -> FakeApiClient:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

    def delete_template(template_id: str, *, client: FakeApiClient) -> Response[None]:
        observed_delete["template_id"] = template_id
        observed_delete["delete_auth_header_name"] = client.auth_header_name
        observed_delete["delete_prefix"] = client.prefix
        observed_delete["delete_token"] = client.token
        return Response(
            status_code=HTTPStatus.NO_CONTENT,
            content=b"",
            headers={},
            parsed=None,
        )

    monkeypatch.setattr("e2b.api.ApiClient", FakeApiClient)
    monkeypatch.setattr(
        "e2b.api.client.api.templates.delete_templates_template_id.sync_detailed",
        delete_template,
    )

    builder = E2BPreparedRuntimeBuilder(
        backend_resolver=resolver,
        registry_service_account_json={
            "type": "service_account",
            "client_email": "builder@test-project.iam.gserviceaccount.com",
            "private_key": "not-a-real-key",
        },
    )

    await builder.delete_prepared_runtime(
        PreparedRuntimeCleanupRequest(
            execution_backend_id="execb_456",
            provider=ExecutionBackendProvider.E2B,
            prepared_ref="dari-123-456",
            metadata_json={"template_id": "tpl_lookup"},
        )
    )

    assert resolver.calls == ["execb_456"]
    assert observed_delete == {
        "api_key": "e2b_test_key",
        "base_url": "https://api.e2b.app",
        "require_api_key": True,
        "template_id": "tpl_lookup",
        "delete_auth_header_name": "X-API-KEY",
        "delete_prefix": "",
        "delete_token": "e2b_test_key",
    }
