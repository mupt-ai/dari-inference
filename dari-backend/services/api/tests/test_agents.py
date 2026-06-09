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
from agent_host.application.bundle_inspection import load_bundle_from_archive_bytes
from agent_host.application.source_snapshot_metadata import (
    normalize_source_snapshot_metadata,
)
from agent_host.contracts import InlineSourceBundle
from agent_host.db import (
    Agent,
    AgentWebhook,
    ModelRouter,
    Organization,
    Session,
    SourceSnapshot,
    Version,
)
from agent_host.domain import (
    SourceSnapshotOrigin,
    SourceSnapshotStatus,
)
from agent_host.execution import (
    PreparedRuntimeBuildFailure,
    PreparedRuntimeBuildPlatformError,
    InMemorySourceSnapshotObjectStore,
)
from agent_host.application.starter_agents import _build_hello_pi_archive_bytes
from tests.helpers import (
    build_archive_bytes,
    build_expected_runtime_metadata,
    build_manifest_payload,
    build_reserve_payload,
    build_test_app,
    create_ready_source_snapshot,
    ensure_test_manifest_sandbox_credential,
    install_test_supabase_user,
)

_MANIFEST_SANDBOX = {"provider": "e2b", "provider_api_key_secret": "E2B_API_KEY"}


def _test_api_key_organization_id(api_key: str = "test-api-key") -> str:
    suffix = hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:12]
    return f"org_test_{suffix}"


async def _insert_model_router(app, organization_id: str, router_id: str) -> None:
    async with app.state.db_session_factory() as session:
        organization = await session.get(Organization, organization_id)
        assert organization is not None
        session.add(
            ModelRouter(
                id=router_id,
                organization_id=organization.id,
                name="Agent router",
                enabled_models=["openai/gpt-4.1-mini"],
                provider_names=["openai"],
                provider_keys_ciphertext=base64.b64encode(b"{}").decode("ascii"),
                provider_keys_kms_key_name="test-kms://local",
                created_by_user_id=organization.created_by_user_id,
            )
        )
        await session.commit()


def _user_auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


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
) -> tuple[Agent | None, list[Version], list[SourceSnapshot]]:
    async with app.state.db_session_factory() as session:
        agent = await session.get(Agent, agent_id)
        versions = list(
            (
                await session.execute(
                    select(Version).order_by(Version.created_at.asc(), Version.id.asc())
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
    return agent, versions, snapshots


async def _load_agent_webhook(app, agent_id: str) -> AgentWebhook | None:
    async with app.state.db_session_factory() as session:
        return await session.get(AgentWebhook, agent_id)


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


def test_agent_webhook_config_create_rotate_and_clear() -> None:
    app = build_test_app()
    archive_bytes = build_archive_bytes(sandbox=_MANIFEST_SANDBOX)

    with TestClient(app, base_url="https://dev-api.dari.dev") as client:
        ensure_test_manifest_sandbox_credential(client.app)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        created = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "source_snapshot_id": source_snapshot_id,
            },
        )
        assert created.status_code == 201
        agent_id = created.json()["id"]

        missing = client.get(
            f"/v1/agents/{agent_id}/webhook",
            headers={"Authorization": "Bearer test-api-key"},
        )
        assert missing.status_code == 200
        missing_body = missing.json()
        assert missing_body["webhook_url"] is None
        assert missing_body["signing_enabled"] is False
        assert missing_body["event_types"] == []
        assert missing_body["default_event_types"] == ["tool.call_requested"]
        assert [option["value"] for option in missing_body["event_type_options"]] == [
            "tool.call_requested",
            "session.completed",
            "session.failed",
            "batch.completed",
            "batch.failed",
            "batch.partial_failed",
        ]
        assert missing_body["signing_secret"] is None

        configured = client.put(
            f"/v1/agents/{agent_id}/webhook",
            headers={"Authorization": "Bearer test-api-key"},
            json={"webhook_url": "https://example.com/dari/webhook"},
        )
        assert configured.status_code == 200
        configured_body = configured.json()
        assert configured_body["webhook_url"] == "https://example.com/dari/webhook"
        assert configured_body["signing_enabled"] is True
        assert configured_body["event_types"] == ["tool.call_requested"]
        assert configured_body["default_event_types"] == ["tool.call_requested"]
        assert configured_body["signing_secret"].startswith("whsec_")

        fetched = client.get(
            f"/v1/agents/{agent_id}/webhook",
            headers={"Authorization": "Bearer test-api-key"},
        )
        assert fetched.status_code == 200
        assert fetched.json()["event_types"] == ["tool.call_requested"]
        assert fetched.json()["signing_secret"] is None

        updated_events = client.put(
            f"/v1/agents/{agent_id}/webhook",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "webhook_url": "https://example.com/dari/webhook",
                "event_types": [
                    "tool.call_requested",
                    "session.completed",
                    "batch.completed",
                ],
            },
        )
        assert updated_events.status_code == 200
        assert updated_events.json()["event_types"] == [
            "tool.call_requested",
            "session.completed",
            "batch.completed",
        ]

        rotated = client.post(
            f"/v1/agents/{agent_id}/webhook/rotate-secret",
            headers={"Authorization": "Bearer test-api-key"},
        )
        assert rotated.status_code == 200
        rotated_body = rotated.json()
        assert rotated_body["signing_secret"].startswith("whsec_")
        assert rotated_body["signing_secret"] != configured_body["signing_secret"]

        cleared = client.delete(
            f"/v1/agents/{agent_id}/webhook",
            headers={"Authorization": "Bearer test-api-key"},
        )
        assert cleared.status_code == 200
        cleared_body = cleared.json()
        assert cleared_body["webhook_url"] is None
        assert cleared_body["signing_enabled"] is False
        assert cleared_body["event_types"] == []
        assert cleared_body["default_event_types"] == ["tool.call_requested"]
        assert cleared_body["signing_secret"] is None

        assert asyncio.run(_load_agent_webhook(app, agent_id)) is None


def test_agent_webhook_config_rejects_prod_policy_invalid_url() -> None:
    app = build_test_app(dari_env="prod")
    archive_bytes = build_archive_bytes(sandbox=_MANIFEST_SANDBOX)

    with TestClient(app, base_url="https://dev-api.dari.dev") as client:
        ensure_test_manifest_sandbox_credential(client.app)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        created = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "source_snapshot_id": source_snapshot_id,
            },
        )
        assert created.status_code == 201
        agent_id = created.json()["id"]

        configured = client.put(
            f"/v1/agents/{agent_id}/webhook",
            headers={"Authorization": "Bearer test-api-key"},
            json={"webhook_url": "http://example.com/dari/webhook"},
        )

        assert configured.status_code == 400
        assert "absolute http(s) URL" in configured.json()["detail"]
        assert asyncio.run(_load_agent_webhook(app, agent_id)) is None


def test_create_agent_persists_ready_source_snapshot_and_active_version() -> None:
    app = build_test_app()
    archive_bytes = build_archive_bytes(sandbox=_MANIFEST_SANDBOX)

    with TestClient(app, base_url="https://dev-api.dari.dev") as client:
        ensure_test_manifest_sandbox_credential(client.app)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        response = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "source_snapshot_id": source_snapshot_id,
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

        store = app.state.object_store
        assert isinstance(store, InMemorySourceSnapshotObjectStore)
        assert list(store._objects.values()) == [archive_bytes]

        agent, versions, snapshots = asyncio.run(_load_agent_state(app, payload["id"]))

    assert agent is not None
    assert agent.active_version_id == payload["version_id"]
    assert len(versions) == 1
    assert len(snapshots) == 1
    assert versions[0].source_snapshot_id == snapshots[0].id
    assert versions[0].source_bundle_key == snapshots[0].object_key
    assert snapshots[0].origin is SourceSnapshotOrigin.CI
    assert snapshots[0].status is SourceSnapshotStatus.READY


def test_create_agent_uses_configured_public_api_base_url_for_agent_url() -> None:
    app = build_test_app(public_api_base_url="https://dev-api.dari.dev")
    archive_bytes = build_archive_bytes(sandbox=_MANIFEST_SANDBOX)

    with TestClient(app, base_url="http://dev-api.dari.dev") as client:
        ensure_test_manifest_sandbox_credential(client.app)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        response = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "source_snapshot_id": source_snapshot_id,
            },
        )

    assert response.status_code == 201
    payload = response.json()
    assert payload["agent_url"] == f"https://dev-api.dari.dev/v1/agents/{payload['id']}"


def test_create_agent_with_existing_name_publishes_new_version() -> None:
    app = build_test_app()
    archive_bytes = build_archive_bytes(sandbox=_MANIFEST_SANDBOX)

    with TestClient(app, base_url="https://dev-api.dari.dev") as client:
        ensure_test_manifest_sandbox_credential(client.app)
        first_source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        first = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={"source_snapshot_id": first_source_snapshot_id},
        )
        assert first.status_code == 201
        first_payload = first.json()

        second_source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        second = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={"source_snapshot_id": second_source_snapshot_id},
        )

    assert second.status_code == 201
    second_payload = second.json()
    assert second_payload["id"] == first_payload["id"]
    assert second_payload["version_id"] != first_payload["version_id"]
    assert second_payload["active_version_id"] == second_payload["version_id"]


def test_publish_version_stores_new_snapshot_and_updates_active_version() -> None:
    app = build_test_app()
    initial_archive = build_archive_bytes(sandbox=_MANIFEST_SANDBOX)
    next_archive = build_archive_bytes(sandbox=_MANIFEST_SANDBOX, suffix=b"// v2\n")

    with TestClient(app, base_url="https://dev-api.dari.dev") as client:
        ensure_test_manifest_sandbox_credential(client.app)
        initial_source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=initial_archive,
        )
        created = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "source_snapshot_id": initial_source_snapshot_id,
                "runtime_metadata": {"language": "typescript"},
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

        store = app.state.object_store
        assert isinstance(store, InMemorySourceSnapshotObjectStore)
        assert list(store._objects.values()) == [initial_archive, next_archive]

        agent, versions, snapshots = asyncio.run(
            _load_agent_state(app, created_payload["id"])
        )

    assert agent is not None
    assert agent.active_version_id == published_payload["version_id"]
    assert len(versions) == 2
    assert len(snapshots) == 2
    assert all(snapshot.status is SourceSnapshotStatus.READY for snapshot in snapshots)
    latest_version = next(
        version for version in versions if version.id == published_payload["version_id"]
    )
    assert latest_version.runtime_metadata_json == build_expected_runtime_metadata(
        {
            "language": "typescript",
            "agent_host": {
                "managed_resources": {
                    "tool_profile": {
                        "builtin_tools": ["read", "bash", "edit", "write"]
                    },
                },
                "manifest_sandbox_prepared_runtime": {
                    "provider": "e2b",
                    "template_id": (
                        f"tpl_{published_payload['version_id']}_manifest-e2b"
                    ),
                },
            },
        }
    )
    assert latest_version.manifest_json == build_manifest_payload(
        sandbox=_MANIFEST_SANDBOX
    )


def test_agent_model_backend_persists_and_updates_router_selection() -> None:
    app = build_test_app()
    archive_bytes = build_archive_bytes(sandbox=_MANIFEST_SANDBOX)

    with TestClient(app, base_url="https://dev-api.dari.dev") as client:
        ensure_test_manifest_sandbox_credential(client.app)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        organization_id = _test_api_key_organization_id()
        asyncio.run(_insert_model_router(app, organization_id, "rtr_agent"))

        created = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "source_snapshot_id": source_snapshot_id,
                "runtime_metadata": {
                    "agent_host": {
                        "model_backend": {
                            "kind": "router",
                            "router_id": "rtr_agent",
                        }
                    }
                },
            },
        )
        assert created.status_code == 201
        agent_id = created.json()["agent_id"]

        backend = client.get(
            f"/v1/agents/{agent_id}/model-backend",
            headers={"Authorization": "Bearer test-api-key"},
        )
        updated = client.put(
            f"/v1/agents/{agent_id}/model-backend",
            headers={"Authorization": "Bearer test-api-key"},
            json={"kind": "direct"},
        )

        assert backend.status_code == 200
        assert backend.json()["backend"] == {"kind": "router", "router_id": "rtr_agent"}
        assert backend.json()["direct_model"] == {
            "provider": None,
            "model": "openai/gpt-5.5",
            "llm_id": "default",
        }
        assert updated.status_code == 200
        assert updated.json()["backend"] == {"kind": "direct", "router_id": None}
        assert updated.json()["active_version_id"] != created.json()["version_id"]

        agent, versions, _snapshots = asyncio.run(_load_agent_state(app, agent_id))

    assert agent is not None
    assert agent.active_version_id == updated.json()["active_version_id"]
    assert len(versions) == 2
    active_version = next(
        version for version in versions if version.id == agent.active_version_id
    )
    assert active_version.runtime_metadata_json["agent_host"]["model_backend"] == {
        "kind": "direct"
    }


def test_create_agent_rejects_unknown_router_model_backend() -> None:
    app = build_test_app()
    archive_bytes = build_archive_bytes(sandbox=_MANIFEST_SANDBOX)

    with TestClient(app) as client:
        ensure_test_manifest_sandbox_credential(client.app)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        response = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "source_snapshot_id": source_snapshot_id,
                "runtime_metadata": {
                    "agent_host": {
                        "model_backend": {
                            "kind": "router",
                            "router_id": "rtr_missing",
                        }
                    }
                },
            },
        )

    assert response.status_code == 400
    assert "Unknown router 'rtr_missing'" in response.json()["detail"]


def test_create_agent_rejects_pending_source_snapshot() -> None:
    app = build_test_app()
    archive_bytes = build_archive_bytes(sandbox=_MANIFEST_SANDBOX)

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
                "source_snapshot_id": source_snapshot_id,
            },
        )

        assert response.status_code == 400
        assert response.json()["detail"] == (
            f"Snapshot {source_snapshot_id!r} is not ready for publish."
        )

        store = app.state.object_store
        assert isinstance(store, InMemorySourceSnapshotObjectStore)
        assert store._objects == {}


def test_create_agent_rejects_invalid_manifest_env_key() -> None:
    app = build_test_app()
    archive_bytes = build_archive_bytes(
        sandbox=_MANIFEST_SANDBOX,
        env={"app_env": "test"},
    )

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
                "source_snapshot_id": source_snapshot_id,
            },
        )

        assert response.status_code == 400
        assert "env.app_env" in response.json()["detail"]
        assert "^[A-Z_][A-Z0-9_]*$" in response.json()["detail"]


def test_create_pi_agent_returns_422_when_prepared_runtime_build_fails() -> None:
    class FailingPreparedRuntimeBuilder:
        async def build_prepared_runtime(self, request) -> None:  # noqa: ANN001
            del request
            raise PreparedRuntimeBuildFailure("E2B template build failed.")

        async def delete_prepared_runtime(self, request) -> None:  # noqa: ANN001
            del request

    app = build_test_app()
    archive_bytes = build_archive_bytes(harness="pi", sandbox=_MANIFEST_SANDBOX)

    with TestClient(app) as client:
        ensure_test_manifest_sandbox_credential(client.app)
        app.state.agent_publishing_service = AgentPublishingService(
            object_store=app.state.object_store,
            organization_credential_resolver=(
                app.state.agent_publishing_service._organization_credential_resolver
            ),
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
                "source_snapshot_id": source_snapshot_id,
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
    archive_bytes = build_archive_bytes(harness="pi", sandbox=_MANIFEST_SANDBOX)

    with TestClient(app) as client:
        ensure_test_manifest_sandbox_credential(client.app)
        app.state.agent_publishing_service = AgentPublishingService(
            object_store=app.state.object_store,
            organization_credential_resolver=(
                app.state.agent_publishing_service._organization_credential_resolver
            ),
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
                "source_snapshot_id": source_snapshot_id,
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
                "source_snapshot_id": source_snapshot_id,
            },
        )

    assert response.status_code == 400
    assert "harness" in response.json()["detail"]
    assert "harness.kind" in response.json()["detail"]


def test_publish_unknown_agent_does_not_create_version() -> None:
    app = build_test_app()
    archive_bytes = build_archive_bytes(sandbox=_MANIFEST_SANDBOX)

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
            },
        )

        assert response.status_code == 404

        agent, versions, snapshots = asyncio.run(_load_agent_state(app, "agt_missing"))

    assert agent is None
    assert versions == []
    assert len(snapshots) == 1
    assert snapshots[0].id == source_snapshot_id


def test_publish_version_rejects_invalid_manifest_secret_name() -> None:
    app = build_test_app()
    archive_bytes = build_archive_bytes(sandbox=_MANIFEST_SANDBOX)
    next_archive = build_archive_bytes(
        sandbox=_MANIFEST_SANDBOX,
        secrets=["openai_api_key"],
        suffix=b"// v2\n",
    )

    with TestClient(app) as client:
        ensure_test_manifest_sandbox_credential(client.app)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        created = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "source_snapshot_id": source_snapshot_id,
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
            },
        )

    assert response.status_code == 400
    assert "secrets" in response.json()["detail"]
    assert "^[A-Z_][A-Z0-9_]*$" in response.json()["detail"]


def test_inline_source_payload_is_rejected() -> None:
    app = build_test_app()
    archive_bytes = build_archive_bytes()

    with TestClient(app) as client:
        response = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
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
    initial_archive = build_archive_bytes(sandbox=_MANIFEST_SANDBOX)
    next_archive = build_archive_bytes(sandbox=_MANIFEST_SANDBOX, suffix=b"// v2\n")

    with TestClient(app, base_url="https://dev-api.dari.dev") as client:
        ensure_test_manifest_sandbox_credential(client.app)
        initial_source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=initial_archive,
        )
        created = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "source_snapshot_id": initial_source_snapshot_id,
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


def test_create_session_can_pin_explicit_agent_version() -> None:
    app = build_test_app()
    initial_archive = build_archive_bytes(sandbox=_MANIFEST_SANDBOX)
    next_archive = build_archive_bytes(sandbox=_MANIFEST_SANDBOX, suffix=b"// v2\n")

    with TestClient(app, base_url="https://dev-api.dari.dev") as client:
        ensure_test_manifest_sandbox_credential(client.app)
        initial_source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=initial_archive,
        )
        created = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "source_snapshot_id": initial_source_snapshot_id,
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
            },
        )
        assert published.status_code == 201

        explicit_session = client.post(
            f"/v1/agents/{created_payload['id']}/sessions",
            headers={"Authorization": "Bearer test-api-key"},
            json={"version_id": created_payload["version_id"]},
        )

    explicit_payload = explicit_session.json()
    assert explicit_session.status_code == 201
    assert explicit_payload["agent_id"] == created_payload["id"]
    assert explicit_payload["version_id"] == created_payload["version_id"]


def test_create_session_rejects_version_from_another_agent() -> None:
    app = build_test_app()

    with TestClient(app) as client:
        first = _create_agent_for_api_key(client, api_key="owner-key")
        second = _create_agent_for_api_key(
            client, api_key="owner-key", name="other-agent"
        )

        response = client.post(
            f"/v1/agents/{first['id']}/sessions",
            headers={"Authorization": "Bearer owner-key"},
            json={"version_id": second["version_id"]},
        )

    assert response.status_code == 404


def test_create_session_rejects_unknown_explicit_version() -> None:
    app = build_test_app()

    with TestClient(app) as client:
        created = _create_agent_for_api_key(client, api_key="owner-key")

        response = client.post(
            f"/v1/agents/{created['id']}/sessions",
            headers={"Authorization": "Bearer owner-key"},
            json={"version_id": "ver_missing"},
        )

    assert response.status_code == 404


def test_create_session_rejects_empty_explicit_version() -> None:
    app = build_test_app()

    with TestClient(app) as client:
        created = _create_agent_for_api_key(client, api_key="owner-key")

        response = client.post(
            f"/v1/agents/{created['id']}/sessions",
            headers={"Authorization": "Bearer owner-key"},
            json={"version_id": ""},
        )

    assert response.status_code == 404


def test_create_session_returns_403_for_non_owner() -> None:
    app = build_test_app()
    archive_bytes = build_archive_bytes(sandbox=_MANIFEST_SANDBOX)

    with TestClient(app) as client:
        ensure_test_manifest_sandbox_credential(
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
                "source_snapshot_id": source_snapshot_id,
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


def test_create_session_accepts_name_and_list_agent_sessions_returns_it() -> None:
    app = build_test_app()

    with TestClient(app) as client:
        created = _create_agent_for_api_key(client, api_key="owner-key")

        created_session = client.post(
            f"/v1/agents/{created['id']}/sessions",
            headers={"Authorization": "Bearer owner-key"},
            json={"name": "debug run"},
        )
        listed = client.get(
            f"/v1/agents/{created['id']}/sessions",
            headers={"Authorization": "Bearer owner-key"},
        )

    assert created_session.status_code == 201, created_session.text
    session_payload = created_session.json()
    assert session_payload["name"] == "debug run"
    assert listed.status_code == 200, listed.text
    listed_payload = listed.json()
    assert listed_payload["agent"]["id"] == created["id"]
    assert listed_payload["sessions"] == [
        {
            "id": session_payload["id"],
            "name": "debug run",
            "message_count": 0,
            "created_at": session_payload["created_at"],
            "last_message_created_at": None,
        }
    ]


def _create_agent_for_api_key(
    client: TestClient,
    *,
    api_key: str,
    name: str = "support-agent",
) -> dict[str, Any]:
    ensure_test_manifest_sandbox_credential(client.app, api_key=api_key)
    source_snapshot_id = create_ready_source_snapshot(
        client=client,
        archive_bytes=build_archive_bytes(name=name, sandbox=_MANIFEST_SANDBOX),
        api_key=api_key,
    )
    response = client.post(
        "/v1/agents",
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "source_snapshot_id": source_snapshot_id,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_dashboard_starter_agent_bundle_includes_code_first_tool() -> None:
    manifest = load_bundle_from_archive_bytes(_build_hello_pi_archive_bytes())

    assert len(manifest.custom_tools) == 1
    tool = manifest.custom_tools[0]
    assert tool.name == "repo_search"
    assert tool.source_path == "tools/repo_search"
    assert tool.input_schema_json is not None
    assert tool.input_schema_json["properties"]["query"]["type"] == "string"
    assert tool.handler == "tools/repo_search/tool.ts:handler"
    assert tool.retries == 2
    assert tool.timeout_seconds == 20


def test_dashboard_can_create_starter_agent_without_cli() -> None:
    app = build_test_app()

    with TestClient(app) as client:
        user_token = install_test_supabase_user(
            client.app,
            token="header.user.payload",
            subject="sup_starter_user",
            email="starter@example.test",
            display_name="Starter User",
        )
        bootstrapped = client.post(
            "/v1/me/bootstrap",
            headers=_user_auth_headers(user_token),
        )
        assert bootstrapped.status_code == 200
        organization_id = bootstrapped.json()["organizations"][0]["id"]

        created = client.post(
            f"/v1/organizations/{organization_id}/agents/starter",
            headers=_user_auth_headers(user_token),
        )
        listed = client.get(
            f"/v1/organizations/{organization_id}/agents",
            headers=_user_auth_headers(user_token),
        )
        repeated = client.post(
            f"/v1/organizations/{organization_id}/agents/starter",
            headers=_user_auth_headers(user_token),
        )

    assert created.status_code == 201, created.text
    created_payload = created.json()
    assert created_payload["agent_id"].startswith("agt_")
    assert created_payload["active_version_id"] is None
    assert created_payload["version_id"] is None
    assert listed.status_code == 200
    agents = listed.json()["agents"]
    assert [agent["name"] for agent in agents] == ["hello-pi"]
    assert agents[0]["id"] == created_payload["agent_id"]
    assert agents[0]["active_version_id"] is None
    assert repeated.status_code == 201, repeated.text
    repeated_payload = repeated.json()
    assert repeated_payload["agent_id"] == created_payload["agent_id"]
    assert repeated_payload["active_version_id"] is None


def test_list_agents_returns_only_caller_org_agents() -> None:
    app = build_test_app()

    with TestClient(app) as client:
        mine = _create_agent_for_api_key(client, api_key="owner-key")
        _create_agent_for_api_key(client, api_key="other-key")

        response = client.get(
            "/v1/agents",
            headers={"Authorization": "Bearer owner-key"},
        )

    assert response.status_code == 200
    payload = response.json()
    ids = [agent["id"] for agent in payload["agents"]]
    assert ids == [mine["id"]]
    agent = payload["agents"][0]
    assert agent["name"] == "support-agent"
    assert agent["active_version_id"] == mine["active_version_id"]
    assert agent["deleted_at"] is None


def test_list_agents_hides_soft_deleted() -> None:
    app = build_test_app()

    with TestClient(app) as client:
        kept = _create_agent_for_api_key(client, api_key="owner-key")
        removed = _create_agent_for_api_key(
            client, api_key="owner-key", name="removed-agent"
        )

        deleted = client.delete(
            f"/v1/agents/{removed['id']}",
            headers={"Authorization": "Bearer owner-key"},
        )
        assert deleted.status_code == 200

        response = client.get(
            "/v1/agents",
            headers={"Authorization": "Bearer owner-key"},
        )

    assert response.status_code == 200
    ids = [agent["id"] for agent in response.json()["agents"]]
    assert ids == [kept["id"]]


def test_list_agents_returns_all_owned_agents() -> None:
    app = build_test_app()

    with TestClient(app) as client:
        first = _create_agent_for_api_key(client, api_key="owner-key")
        second = _create_agent_for_api_key(
            client, api_key="owner-key", name="second-agent"
        )
        third = _create_agent_for_api_key(
            client, api_key="owner-key", name="third-agent"
        )

        response = client.get(
            "/v1/agents",
            headers={"Authorization": "Bearer owner-key"},
        )

    ids = {agent["id"] for agent in response.json()["agents"]}
    assert ids == {first["id"], second["id"], third["id"]}


def test_delete_agent_soft_deletes_and_returns_body() -> None:
    app = build_test_app()

    with TestClient(app) as client:
        created = _create_agent_for_api_key(client, api_key="owner-key")

        response = client.delete(
            f"/v1/agents/{created['id']}",
            headers={"Authorization": "Bearer owner-key"},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["id"] == created["id"]
    assert payload["name"] == "support-agent"
    assert payload["deleted_at"] is not None


def test_delete_agent_is_idempotent() -> None:
    app = build_test_app()

    with TestClient(app) as client:
        created = _create_agent_for_api_key(client, api_key="owner-key")

        first = client.delete(
            f"/v1/agents/{created['id']}",
            headers={"Authorization": "Bearer owner-key"},
        )
        second = client.delete(
            f"/v1/agents/{created['id']}",
            headers={"Authorization": "Bearer owner-key"},
        )

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["deleted_at"] == second.json()["deleted_at"]


def test_delete_agent_returns_404_for_unknown() -> None:
    app = build_test_app()

    with TestClient(app) as client:
        response = client.delete(
            "/v1/agents/agt_missing",
            headers={"Authorization": "Bearer test-api-key"},
        )

    assert response.status_code == 404


def test_delete_agent_returns_403_for_cross_org() -> None:
    app = build_test_app()

    with TestClient(app) as client:
        created = _create_agent_for_api_key(client, api_key="owner-key")
        ensure_test_manifest_sandbox_credential(client.app, api_key="other-key")

        response = client.delete(
            f"/v1/agents/{created['id']}",
            headers={"Authorization": "Bearer other-key"},
        )

    assert response.status_code == 403


def test_publish_version_on_deleted_agent_returns_404() -> None:
    app = build_test_app()

    with TestClient(app) as client:
        created = _create_agent_for_api_key(client, api_key="owner-key")
        deleted = client.delete(
            f"/v1/agents/{created['id']}",
            headers={"Authorization": "Bearer owner-key"},
        )
        assert deleted.status_code == 200

        next_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=build_archive_bytes(
                sandbox=_MANIFEST_SANDBOX, suffix=b"// v2\n"
            ),
            api_key="owner-key",
        )
        response = client.post(
            f"/v1/agents/{created['id']}/versions",
            headers={"Authorization": "Bearer owner-key"},
            json={
                "source_snapshot_id": next_snapshot_id,
            },
        )

    assert response.status_code == 404


def test_create_session_on_deleted_agent_returns_404() -> None:
    app = build_test_app()

    with TestClient(app) as client:
        created = _create_agent_for_api_key(client, api_key="owner-key")
        deleted = client.delete(
            f"/v1/agents/{created['id']}",
            headers={"Authorization": "Bearer owner-key"},
        )
        assert deleted.status_code == 200

        response = client.post(
            f"/v1/agents/{created['id']}/sessions",
            headers={"Authorization": "Bearer owner-key"},
        )

    assert response.status_code == 404


def test_agent_versions_list_and_bundle_view() -> None:
    app = build_test_app()
    archive_bytes = build_archive_bytes(sandbox=_MANIFEST_SANDBOX)
    archive_sha = hashlib.sha256(archive_bytes).hexdigest()

    with TestClient(app, base_url="https://dev-api.dari.dev") as client:
        ensure_test_manifest_sandbox_credential(client.app)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        created = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "source_snapshot_id": source_snapshot_id,
            },
        )
        assert created.status_code == 201
        agent_id = created.json()["id"]
        version_id = created.json()["version_id"]

        listed = client.get(
            f"/v1/agents/{agent_id}/versions",
            headers={"Authorization": "Bearer test-api-key"},
        )
        assert listed.status_code == 200
        listed_body = listed.json()
        assert listed_body["agent"]["id"] == agent_id
        assert listed_body["versions"][0]["id"] == version_id
        assert listed_body["versions"][0]["is_active"] is True
        assert listed_body["versions"][0]["archive_sha256"] == archive_sha

        detail = client.get(
            f"/v1/agents/{agent_id}/versions/{version_id}",
            headers={"Authorization": "Bearer test-api-key"},
        )
        assert detail.status_code == 200
        assert detail.json()["manifest"]["name"] == "support-agent"

        tree = client.get(
            f"/v1/agents/{agent_id}/versions/{version_id}/bundle",
            headers={"Authorization": "Bearer test-api-key"},
        )
        assert tree.status_code == 200
        paths = {entry["path"] for entry in tree.json()["files"]}
        assert "dari.yml" in paths
        assert "tools/repo_search/handler.ts" in paths

        file_resp = client.get(
            f"/v1/agents/{agent_id}/versions/{version_id}/bundle/file",
            params={"path": "dari.yml"},
            headers={"Authorization": "Bearer test-api-key"},
        )
        assert file_resp.status_code == 200
        assert "support-agent" in file_resp.json()["content"]

        invalid = client.get(
            f"/v1/agents/{agent_id}/versions/{version_id}/bundle/file",
            params={"path": "../secret"},
            headers={"Authorization": "Bearer test-api-key"},
        )
        assert invalid.status_code == 400
