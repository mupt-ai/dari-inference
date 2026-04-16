from __future__ import annotations

import asyncio
import base64
import hashlib
from types import SimpleNamespace
from typing import Any, Protocol

from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select

from agent_host.application import AgentPublishingService
from agent_host.application.source_snapshot_metadata import (
    normalize_source_snapshot_metadata,
)
from agent_host.contracts import InlineSourceBundle
from agent_host.db import Agent, PreparedRuntimeRef, Session, SourceSnapshot, Version
from agent_host.domain import (
    SourceSnapshotOrigin,
    SourceSnapshotStatus,
)
from agent_host.execution import (
    PreparedRuntimeBuildFailure,
    PreparedRuntimeBuildPlatformError,
    InMemorySourceSnapshotObjectStore,
    RuntimeImageBuildFailure,
    RuntimeImageBuildPlatformError,
)
from tests.helpers import (
    build_archive_bytes,
    build_expected_runtime_metadata,
    build_manifest_payload,
    build_reserve_payload,
    build_test_app,
    create_ready_source_snapshot,
    ensure_test_execution_backend,
    ensure_test_organization_credential,
)


class SourceUploadPayloadLike(Protocol):
    """Minimal source-upload shape needed for route translation."""

    sha256: str
    size_bytes: int
    bundle_base64: str
    metadata: dict[str, Any] | None


def build_inline_source_bundle(source: SourceUploadPayloadLike) -> InlineSourceBundle:
    """Convert a validated HTTP source payload into a shared contract."""
    normalized_metadata = normalize_source_snapshot_metadata(source.metadata)
    return InlineSourceBundle(
        archive_bytes=_decode_inline_source_payload(source),
        archive_sha256=source.sha256.lower(),
        size_bytes=source.size_bytes,
        origin=normalized_metadata.origin,
        audit_metadata=normalized_metadata.audit_metadata,
        metadata=normalized_metadata.metadata,
    )


def _decode_inline_source_payload(source: SourceUploadPayloadLike) -> bytes:
    try:
        payload = base64.b64decode(source.bundle_base64, validate=True)
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail="source.bundle_base64 must be valid base64 data",
        ) from exc

    if len(payload) != source.size_bytes:
        raise HTTPException(
            status_code=400,
            detail="source.size_bytes did not match the decoded bundle size",
        )

    digest = hashlib.sha256(payload).hexdigest()
    if digest != source.sha256.lower():
        raise HTTPException(
            status_code=400,
            detail="source.sha256 did not match the decoded bundle checksum",
        )

    return payload


async def _load_agent_state(
    app, agent_id: str
) -> tuple[Agent | None, list[Version], list[PreparedRuntimeRef], list[SourceSnapshot]]:
    async with app.state.db_session_factory() as session:
        agent = await session.get(Agent, agent_id)
        versions = list(
            (
                await session.execute(
                    select(Version).order_by(Version.created_at.asc(), Version.id.asc())
                )
            ).scalars()
        )
        prepared_runtime_refs = list(
            (
                await session.execute(
                    select(PreparedRuntimeRef).order_by(
                        PreparedRuntimeRef.created_at.asc(),
                        PreparedRuntimeRef.id.asc(),
                    )
                )
            ).scalars()
        )
        snapshots = list(
            (
                await session.execute(
                    select(SourceSnapshot).order_by(
                        SourceSnapshot.created_at.asc(),
                        SourceSnapshot.id.asc(),
                    )
                )
            ).scalars()
        )
    return agent, versions, prepared_runtime_refs, snapshots


async def _load_sessions(app) -> list[Session]:
    async with app.state.db_session_factory() as session:
        sessions = list(
            (
                await session.execute(
                    select(Session).order_by(Session.created_at.asc(), Session.id.asc())
                )
            ).scalars()
        )
    return sessions


def _seed_execution_backend(
    app,
    *,
    execution_backend_id: str = "execb_123",
) -> None:
    ensure_test_execution_backend(app, execution_backend_id=execution_backend_id)


def test_create_agent_persists_ready_source_snapshot_and_active_version() -> None:
    app = build_test_app()
    archive_bytes = build_archive_bytes()

    with TestClient(app, base_url="https://dev-api.dari.dev") as client:
        execution_backend_id = ensure_test_execution_backend(client.app)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        response = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "manifest": build_manifest_payload(),
                "source_snapshot_id": source_snapshot_id,
                "execution_backend_id": execution_backend_id,
            },
        )

        assert response.status_code == 201
        payload = response.json()
        assert payload["id"].startswith("agt_")
        assert payload["active_version_id"] == payload["version_id"]
        assert (
            payload["agent_url"]
            == f"https://dev-api.dari.dev/v1/agents/{payload['id']}"
        )

        store = app.state.source_snapshot_object_store
        assert isinstance(store, InMemorySourceSnapshotObjectStore)
        assert list(store._objects.values()) == [archive_bytes]

        agent, versions, prepared_runtime_refs, snapshots = asyncio.run(
            _load_agent_state(app, payload["id"])
        )

    assert agent is not None
    assert agent.active_version_id == payload["version_id"]
    assert len(versions) == 1
    assert len(prepared_runtime_refs) == 1
    assert prepared_runtime_refs[0].version_id == payload["version_id"]
    assert prepared_runtime_refs[0].runtime_image_ref == versions[0].runtime_image_ref
    assert len(snapshots) == 1
    assert versions[0].source_snapshot_id == snapshots[0].id
    assert versions[0].source_bundle_key == snapshots[0].object_key
    assert versions[0].runtime_image_ref is not None
    assert versions[0].runtime_image_ref.endswith(
        f"@sha256:{hashlib.sha256(archive_bytes).hexdigest()}"
    )
    assert versions[0].runtime_image_digest == (
        f"sha256:{hashlib.sha256(archive_bytes).hexdigest()}"
    )
    assert snapshots[0].origin is SourceSnapshotOrigin.CI
    assert snapshots[0].status is SourceSnapshotStatus.READY


def test_create_agent_uses_configured_public_api_base_url_for_agent_url() -> None:
    app = build_test_app(public_api_base_url="https://dev-api.dari.dev")
    archive_bytes = build_archive_bytes()

    with TestClient(app, base_url="http://dev-api.dari.dev") as client:
        execution_backend_id = ensure_test_execution_backend(client.app)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        response = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "manifest": build_manifest_payload(),
                "source_snapshot_id": source_snapshot_id,
                "execution_backend_id": execution_backend_id,
            },
        )

    assert response.status_code == 201
    payload = response.json()
    assert payload["agent_url"] == f"https://dev-api.dari.dev/v1/agents/{payload['id']}"


def test_publish_version_stores_new_snapshot_and_updates_active_version() -> None:
    app = build_test_app()
    initial_archive = build_archive_bytes()
    next_archive = build_archive_bytes(suffix=b"// v2\n")

    with TestClient(app, base_url="https://dev-api.dari.dev") as client:
        execution_backend_id = ensure_test_execution_backend(client.app)
        initial_source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=initial_archive,
        )
        created = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "manifest": build_manifest_payload(),
                "source_snapshot_id": initial_source_snapshot_id,
                "runtime_metadata": {"language": "typescript"},
                "execution_backend_id": execution_backend_id,
            },
        )
        assert created.status_code == 201
        created_payload = created.json()

        next_source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=next_archive,
        )
        published = client.post(
            f"/v1/agents/{created_payload['id']}/versions",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "source_snapshot_id": next_source_snapshot_id,
                "manifest": build_manifest_payload(),
                "execution_backend_id": execution_backend_id,
            },
        )

        assert published.status_code == 201
        published_payload = published.json()
        assert published_payload["agent_id"] == created_payload["id"]
        assert published_payload["version_id"] != created_payload["version_id"]
        assert (
            published_payload["agent_url"]
            == f"https://dev-api.dari.dev/v1/agents/{created_payload['id']}"
        )

        store = app.state.source_snapshot_object_store
        assert isinstance(store, InMemorySourceSnapshotObjectStore)
        assert list(store._objects.values()) == [initial_archive, next_archive]

        agent, versions, prepared_runtime_refs, snapshots = asyncio.run(
            _load_agent_state(app, created_payload["id"])
        )

    assert agent is not None
    assert agent.active_version_id == published_payload["version_id"]
    assert len(versions) == 2
    assert len(prepared_runtime_refs) == 2
    latest_prepared_runtime = next(
        ref
        for ref in prepared_runtime_refs
        if ref.version_id == published_payload["version_id"]
    )
    assert len(snapshots) == 2
    assert all(snapshot.status is SourceSnapshotStatus.READY for snapshot in snapshots)
    latest_version = next(
        version for version in versions if version.id == published_payload["version_id"]
    )
    assert latest_prepared_runtime.runtime_image_ref == latest_version.runtime_image_ref
    assert latest_version.runtime_metadata_json == build_expected_runtime_metadata(
        {"language": "typescript"}
    )
    assert latest_version.manifest_json == build_manifest_payload()
    assert latest_version.runtime_image_ref is not None
    assert latest_version.runtime_image_ref.endswith(
        f"@sha256:{hashlib.sha256(next_archive).hexdigest()}"
    )
    assert latest_version.runtime_image_digest == (
        f"sha256:{hashlib.sha256(next_archive).hexdigest()}"
    )


def test_create_agent_rejects_pending_source_snapshot() -> None:
    app = build_test_app()
    archive_bytes = build_archive_bytes()

    with TestClient(app) as client:
        reserve = client.post(
            "/v1/source-snapshots",
            headers={"Authorization": "Bearer test-api-key"},
            json=build_reserve_payload(archive_bytes),
        )
        assert reserve.status_code == 201
        source_snapshot_id = reserve.json()["source_snapshot_id"]

        response = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "manifest": build_manifest_payload(),
                "source_snapshot_id": source_snapshot_id,
            },
        )

        assert response.status_code == 400
        assert response.json()["detail"] == (
            f"Snapshot {source_snapshot_id!r} is not ready for publish."
        )

        store = app.state.source_snapshot_object_store
        assert isinstance(store, InMemorySourceSnapshotObjectStore)
        assert store._objects == {}


def test_create_agent_rejects_invalid_manifest_env_key() -> None:
    app = build_test_app()
    archive_bytes = build_archive_bytes()

    with TestClient(app) as client:
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        response = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "manifest": build_manifest_payload(env={"app_env": "test"}),
                "source_snapshot_id": source_snapshot_id,
            },
        )

        assert response.status_code == 400
        assert response.json()["detail"] == (
            "Manifest env key 'app_env' must match ^[A-Z_][A-Z0-9_]*$."
        )


def test_create_agent_rejects_manifest_prompt_field() -> None:
    app = build_test_app()
    archive_bytes = build_archive_bytes()

    with TestClient(app) as client:
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        response = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "manifest": {
                    **build_manifest_payload(),
                    "prompt": "prompts/system.md",
                },
                "source_snapshot_id": source_snapshot_id,
            },
        )

        assert response.status_code == 400
        assert response.json()["detail"] == (
            "Manifest manifest contains unsupported fields: 'prompt'."
        )


def test_create_agent_rejects_llm_api_key_secret_in_secrets() -> None:
    app = build_test_app()
    archive_bytes = build_archive_bytes()

    with TestClient(app) as client:
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        response = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "manifest": build_manifest_payload(
                    llm={
                        "model": "gpt-4.1-mini",
                        "base_url": "https://openai-compatible.example/v1",
                        "api_key_secret": "COMPAT_API_KEY",
                    },
                    secrets=["COMPAT_API_KEY"],
                ),
                "source_snapshot_id": source_snapshot_id,
            },
        )

        assert response.status_code == 400
        assert response.json()["detail"] == (
            "Manifest llm.api_key_secret must not also appear in secrets."
        )


def test_create_agent_rejects_llm_when_env_sets_openai_api_key() -> None:
    app = build_test_app()
    archive_bytes = build_archive_bytes()

    with TestClient(app) as client:
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        response = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "manifest": build_manifest_payload(
                    llm={
                        "model": "gpt-4.1-mini",
                        "base_url": "https://openai-compatible.example/v1",
                        "api_key_secret": "COMPAT_API_KEY",
                    },
                    env={"OPENAI_API_KEY": "inline-value"},
                ),
                "source_snapshot_id": source_snapshot_id,
            },
        )

        assert response.status_code == 400
        assert response.json()["detail"] == (
            "Manifest env must not set 'OPENAI_API_KEY' when llm is configured."
        )


def test_create_agent_returns_422_when_runtime_image_build_fails() -> None:
    class FailingBuilder:
        async def build_runtime_image(self, request) -> None:  # noqa: ANN001
            del request
            raise RuntimeImageBuildFailure("Docker build failed.")

    app = build_test_app()
    archive_bytes = build_archive_bytes()

    with TestClient(app) as client:
        execution_backend_id = ensure_test_execution_backend(client.app)
        app.state.agent_publishing_service = AgentPublishingService(
            object_store=app.state.source_snapshot_object_store,
            runtime_image_builder=FailingBuilder(),
        )
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        response = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "manifest": build_manifest_payload(),
                "source_snapshot_id": source_snapshot_id,
                "execution_backend_id": execution_backend_id,
            },
        )

    assert response.status_code == 422
    assert response.json()["detail"] == "Docker build failed."


def test_create_agent_returns_503_when_runtime_image_builder_is_unavailable() -> None:
    class FailingBuilder:
        async def build_runtime_image(self, request) -> None:  # noqa: ANN001
            del request
            raise RuntimeImageBuildPlatformError("Cloud Build is unavailable.")

    app = build_test_app()
    archive_bytes = build_archive_bytes()

    with TestClient(app) as client:
        execution_backend_id = ensure_test_execution_backend(client.app)
        app.state.agent_publishing_service = AgentPublishingService(
            object_store=app.state.source_snapshot_object_store,
            runtime_image_builder=FailingBuilder(),
        )
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        response = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "manifest": build_manifest_payload(),
                "source_snapshot_id": source_snapshot_id,
                "execution_backend_id": execution_backend_id,
            },
        )

    assert response.status_code == 503
    assert response.json()["detail"] == "Cloud Build is unavailable."


def test_create_pi_agent_requires_execution_backend_id_without_manifest_sandbox() -> (
    None
):
    app = build_test_app()
    archive_bytes = build_archive_bytes(harness="pi")

    with TestClient(app) as client:
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        response = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "manifest": build_manifest_payload(harness="pi"),
                "source_snapshot_id": source_snapshot_id,
            },
        )

    assert response.status_code == 400
    assert response.json()["detail"] == "execution_backend_id is required for sdk 'pi'."


def test_create_pi_agent_persists_prepared_runtime_ref() -> None:
    app = build_test_app()
    archive_bytes = build_archive_bytes(harness="pi")

    with TestClient(app) as client:
        _seed_execution_backend(app)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        response = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "manifest": build_manifest_payload(harness="pi"),
                "source_snapshot_id": source_snapshot_id,
                "execution_backend_id": "execb_123",
            },
        )

        assert response.status_code == 201
        payload = response.json()
        _, versions, prepared_runtime_refs, _ = asyncio.run(
            _load_agent_state(app, payload["id"])
        )

    assert len(versions) == 1
    assert versions[0].execution_backend_id == "execb_123"
    assert len(prepared_runtime_refs) == 1
    assert prepared_runtime_refs[0].version_id == payload["version_id"]
    assert prepared_runtime_refs[0].execution_backend_id == "execb_123"
    assert prepared_runtime_refs[0].runtime_image_ref == versions[0].runtime_image_ref


def test_create_pi_agent_allows_manifest_sandbox_without_execution_backend_id() -> None:
    app = build_test_app()
    sandbox_credential_name = "E2B_TEST_API_KEY"
    archive_bytes = build_archive_bytes(
        harness="pi",
        sandbox={
            "provider": "e2b",
            "provider_api_key_secret": sandbox_credential_name,
        },
    )

    with TestClient(app) as client:
        ensure_test_organization_credential(
            client.app,
            name=sandbox_credential_name,
            value="e2b_test_key",
        )
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        response = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "manifest": build_manifest_payload(
                    harness="pi",
                    sandbox={
                        "provider": "e2b",
                        "provider_api_key_secret": sandbox_credential_name,
                    },
                ),
                "source_snapshot_id": source_snapshot_id,
            },
        )

        assert response.status_code == 201
        payload = response.json()
        _, versions, prepared_runtime_refs, _ = asyncio.run(
            _load_agent_state(app, payload["id"])
        )

    assert len(versions) == 1
    assert versions[0].execution_backend_id is None
    assert versions[0].runtime_image_ref is None
    assert versions[0].runtime_image_digest is None
    assert versions[0].manifest_json["sandbox"] == {
        "provider": "e2b",
        "provider_api_key_secret": sandbox_credential_name,
    }
    assert versions[0].runtime_metadata_json == {
        "agent_host": {
            "managed_resources": {
                "system_prompt": "You are a managed API test bundle.\n"
            },
            "manifest_sandbox_prepared_runtime": {
                "provider": "e2b",
                "template_id": f"tpl_{payload['version_id']}_manifest-e2b",
            },
        }
    }
    assert prepared_runtime_refs == []


def test_create_pi_agent_returns_422_when_prepared_runtime_build_fails() -> None:
    class FailingPreparedRuntimeBuilder:
        async def build_prepared_runtime(self, request) -> None:  # noqa: ANN001
            del request
            raise PreparedRuntimeBuildFailure("E2B template build failed.")

        async def delete_prepared_runtime(self, request) -> None:  # noqa: ANN001
            del request

    app = build_test_app()
    archive_bytes = build_archive_bytes(harness="pi")

    with TestClient(app) as client:
        _seed_execution_backend(app)
        app.state.agent_publishing_service = AgentPublishingService(
            object_store=app.state.source_snapshot_object_store,
            runtime_image_builder=app.state.runtime_image_builder,
            prepared_runtime_builder=FailingPreparedRuntimeBuilder(),
        )
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        response = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "manifest": build_manifest_payload(harness="pi"),
                "source_snapshot_id": source_snapshot_id,
                "execution_backend_id": "execb_123",
            },
        )

    assert response.status_code == 422
    assert response.json()["detail"] == "E2B template build failed."


def test_create_pi_agent_returns_503_when_prepared_runtime_builder_is_unavailable() -> (
    None
):
    class FailingPreparedRuntimeBuilder:
        async def build_prepared_runtime(self, request) -> None:  # noqa: ANN001
            del request
            raise PreparedRuntimeBuildPlatformError("E2B is unavailable.")

        async def delete_prepared_runtime(self, request) -> None:  # noqa: ANN001
            del request

    app = build_test_app()
    archive_bytes = build_archive_bytes(harness="pi")

    with TestClient(app) as client:
        _seed_execution_backend(app)
        app.state.agent_publishing_service = AgentPublishingService(
            object_store=app.state.source_snapshot_object_store,
            runtime_image_builder=app.state.runtime_image_builder,
            prepared_runtime_builder=FailingPreparedRuntimeBuilder(),
        )
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        response = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "manifest": build_manifest_payload(harness="pi"),
                "source_snapshot_id": source_snapshot_id,
                "execution_backend_id": "execb_123",
            },
        )

    assert response.status_code == 503
    assert response.json()["detail"] == "E2B is unavailable."


def test_create_agent_rejects_non_pi_manifest() -> None:
    app = build_test_app()
    archive_bytes = build_archive_bytes(harness="other-sdk")

    with TestClient(app) as client:
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        response = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "manifest": build_manifest_payload(harness="other-sdk"),
                "source_snapshot_id": source_snapshot_id,
                "execution_backend_id": "execb_123",
            },
        )

    assert response.status_code == 400
    assert response.json()["detail"] == "Manifest harness must be one of 'pi'."


def test_publish_unknown_agent_does_not_create_version() -> None:
    app = build_test_app()
    archive_bytes = build_archive_bytes()

    with TestClient(app) as client:
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        response = client.post(
            "/v1/agents/agt_missing/versions",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "source_snapshot_id": source_snapshot_id,
                "manifest": build_manifest_payload(),
            },
        )

        assert response.status_code == 404

        agent, versions, prepared_runtime_refs, snapshots = asyncio.run(
            _load_agent_state(app, "agt_missing")
        )

    assert agent is None
    assert versions == []
    assert prepared_runtime_refs == []
    assert len(snapshots) == 1
    assert snapshots[0].id == source_snapshot_id


def test_publish_version_rejects_invalid_manifest_secret_name() -> None:
    app = build_test_app()
    archive_bytes = build_archive_bytes()
    next_archive = build_archive_bytes(suffix=b"// v2\n")

    with TestClient(app) as client:
        execution_backend_id = ensure_test_execution_backend(client.app)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        created = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "manifest": build_manifest_payload(),
                "source_snapshot_id": source_snapshot_id,
                "execution_backend_id": execution_backend_id,
            },
        )
        assert created.status_code == 201
        created_payload = created.json()

        next_source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=next_archive,
        )
        response = client.post(
            f"/v1/agents/{created_payload['id']}/versions",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "source_snapshot_id": next_source_snapshot_id,
                "manifest": build_manifest_payload(secrets=["openai_api_key"]),
            },
        )

    assert response.status_code == 400
    assert response.json()["detail"] == (
        "Manifest secret name 'openai_api_key' must match ^[A-Z_][A-Z0-9_]*$."
    )


def test_inline_source_payload_is_rejected() -> None:
    app = build_test_app()
    archive_bytes = build_archive_bytes()

    with TestClient(app) as client:
        response = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "manifest": build_manifest_payload(),
                "source": {
                    "format": "tar.gz",
                    "sha256": hashlib.sha256(archive_bytes).hexdigest(),
                    "size_bytes": len(archive_bytes),
                    "bundle_base64": "abcd",
                    "type": "upload",
                },
            },
        )

        assert response.status_code == 422


def test_build_inline_source_bundle_normalizes_ci_metadata_aliases() -> None:
    archive_bytes = build_archive_bytes()

    bundle = build_inline_source_bundle(
        SimpleNamespace(
            sha256=hashlib.sha256(archive_bytes).hexdigest(),
            size_bytes=len(archive_bytes),
            bundle_base64=base64.b64encode(archive_bytes).decode("ascii"),
            metadata={
                "commit_sha": "deadbeef",
                "github_run_id": "42",
            },
        )
    )

    assert bundle.origin is SourceSnapshotOrigin.CI
    assert bundle.audit_metadata.git_commit_sha == "deadbeef"
    assert bundle.audit_metadata.ci_run_id == "42"
    assert bundle.audit_metadata.ci_provider == "github_actions"
    assert bundle.metadata == {
        "commit_sha": "deadbeef",
        "github_run_id": "42",
    }


def test_build_inline_source_bundle_preserves_explicit_origin_and_bool_normalization() -> (
    None
):
    archive_bytes = build_archive_bytes()

    bundle = build_inline_source_bundle(
        SimpleNamespace(
            sha256=hashlib.sha256(archive_bytes).hexdigest(),
            size_bytes=len(archive_bytes),
            bundle_base64=base64.b64encode(archive_bytes).decode("ascii"),
            metadata={
                "origin": "local_cli",
                "ci_run_id": "84",
                "git_dirty": "true",
            },
        )
    )

    assert bundle.origin is SourceSnapshotOrigin.LOCAL_CLI
    assert bundle.audit_metadata.ci_run_id == "84"
    assert bundle.audit_metadata.ci_provider == "github_actions"
    assert bundle.audit_metadata.git_dirty is None


def test_create_session_pins_version_active_at_creation_time() -> None:
    app = build_test_app()
    initial_archive = build_archive_bytes()
    next_archive = build_archive_bytes(suffix=b"// v2\n")

    with TestClient(app, base_url="https://dev-api.dari.dev") as client:
        execution_backend_id = ensure_test_execution_backend(client.app)
        initial_source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=initial_archive,
        )
        created = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "manifest": build_manifest_payload(),
                "source_snapshot_id": initial_source_snapshot_id,
                "execution_backend_id": execution_backend_id,
            },
        )
        assert created.status_code == 201
        created_payload = created.json()

        first_session = client.post(
            f"/v1/agents/{created_payload['id']}/sessions",
            headers={"Authorization": "Bearer test-api-key"},
        )

        next_source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=next_archive,
        )
        published = client.post(
            f"/v1/agents/{created_payload['id']}/versions",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "source_snapshot_id": next_source_snapshot_id,
                "manifest": build_manifest_payload(),
                "execution_backend_id": execution_backend_id,
            },
        )
        assert published.status_code == 201
        published_payload = published.json()

        second_session = client.post(
            f"/v1/agents/{created_payload['id']}/sessions",
            headers={"Authorization": "Bearer test-api-key"},
        )

        sessions = asyncio.run(_load_sessions(app))

    first_payload = first_session.json()
    second_payload = second_session.json()
    assert first_session.status_code == 201
    assert second_session.status_code == 201
    assert first_payload["id"].startswith("sess_")
    assert first_payload["agent_id"] == created_payload["id"]
    assert first_payload["version_id"] == created_payload["version_id"]
    assert first_payload["status"] == "idle"
    assert first_payload["last_message_id"] is None
    assert first_payload["last_message_status"] is None
    assert first_payload["created_at"].endswith("Z")
    assert second_payload["version_id"] == published_payload["version_id"]
    assert second_payload["status"] == "idle"
    assert len(sessions) == 2
    assert sessions[0].version_id == created_payload["version_id"]
    assert sessions[0].status == "idle"
    assert sessions[0].last_message_id is None
    assert sessions[0].last_message_status is None
    assert sessions[1].version_id == published_payload["version_id"]
    assert sessions[1].status == "idle"


def test_create_session_returns_403_for_non_owner() -> None:
    app = build_test_app()
    archive_bytes = build_archive_bytes()

    with TestClient(app) as client:
        execution_backend_id = ensure_test_execution_backend(
            client.app,
            api_key="owner-key",
        )
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
            api_key="owner-key",
        )
        created = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer owner-key"},
            json={
                "name": "support-agent",
                "manifest": build_manifest_payload(),
                "source_snapshot_id": source_snapshot_id,
                "execution_backend_id": execution_backend_id,
            },
        )
        assert created.status_code == 201
        created_payload = created.json()

        response = client.post(
            f"/v1/agents/{created_payload['id']}/sessions",
            headers={"Authorization": "Bearer other-key"},
        )

    assert response.status_code == 403


def test_create_session_returns_404_for_unknown_agent() -> None:
    app = build_test_app()

    with TestClient(app) as client:
        response = client.post(
            "/v1/agents/agt_missing/sessions",
            headers={"Authorization": "Bearer test-api-key"},
        )

    assert response.status_code == 404
