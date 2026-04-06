from __future__ import annotations

import asyncio
import hashlib
import io
import tarfile

from fastapi.testclient import TestClient
from sqlalchemy import select

from agent_host.db import Agent, Session, SourceSnapshot, Version
from agent_host.domain import SourceSnapshotOrigin, SourceSnapshotStatus
from agent_host.execution import InMemorySourceSnapshotObjectStore
from tests.helpers import build_test_app


def _build_archive_bytes(*, suffix: bytes = b"") -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(
        fileobj=buffer, mode="w:gz", format=tarfile.PAX_FORMAT
    ) as archive:
        payload = b'export const agent = { name: "support-agent" };\n' + suffix
        member = tarfile.TarInfo("src/agent.ts")
        member.size = len(payload)
        member.mode = 0o644
        member.mtime = 0
        archive.addfile(member, io.BytesIO(payload))
    return buffer.getvalue()


def _build_reserve_payload(archive_bytes: bytes) -> dict[str, object]:
    return {
        "format": "tar.gz",
        "sha256": hashlib.sha256(archive_bytes).hexdigest(),
        "size_bytes": len(archive_bytes),
        "metadata": {
            "commit_sha": "deadbeef",
            "github_run_id": "42",
        },
    }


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


def _create_ready_source_snapshot(
    *,
    app,
    client: TestClient,
    archive_bytes: bytes,
    api_key: str = "test-api-key",
) -> str:
    reserve = client.post(
        "/v1/source-snapshots",
        headers={"Authorization": f"Bearer {api_key}"},
        json=_build_reserve_payload(archive_bytes),
    )
    assert reserve.status_code == 201
    reserved_payload = reserve.json()

    store = app.state.source_snapshot_object_store
    assert isinstance(store, InMemorySourceSnapshotObjectStore)
    asyncio.run(store.upload_bytes(reserved_payload["upload_url"], archive_bytes))

    finalized = client.post(
        f"/v1/source-snapshots/{reserved_payload['source_snapshot_id']}/finalize",
        headers={"Authorization": f"Bearer {api_key}"},
    )
    assert finalized.status_code == 200
    assert finalized.json()["status"] == "ready"
    return reserved_payload["source_snapshot_id"]


def test_create_agent_persists_ready_source_snapshot_and_active_version() -> None:
    app = build_test_app()
    archive_bytes = _build_archive_bytes()

    with TestClient(app, base_url="https://dev-api.dari.dev") as client:
        source_snapshot_id = _create_ready_source_snapshot(
            app=app,
            client=client,
            archive_bytes=archive_bytes,
        )
        response = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "manifest": {
                    "name": "support-agent",
                    "sdk": "opencode",
                    "entrypoint": "src/agent.ts:agent",
                },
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

        store = app.state.source_snapshot_object_store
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


def test_publish_version_stores_new_snapshot_and_updates_active_version() -> None:
    app = build_test_app()
    initial_archive = _build_archive_bytes()
    next_archive = _build_archive_bytes(suffix=b"// v2\n")

    with TestClient(app, base_url="https://dev-api.dari.dev") as client:
        initial_source_snapshot_id = _create_ready_source_snapshot(
            app=app,
            client=client,
            archive_bytes=initial_archive,
        )
        created = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "manifest": {
                    "name": "support-agent",
                    "sdk": "opencode",
                    "entrypoint": "src/agent.ts:agent",
                },
                "source_snapshot_id": initial_source_snapshot_id,
                "runtime_metadata": {"language": "typescript"},
            },
        )
        assert created.status_code == 201
        created_payload = created.json()

        next_source_snapshot_id = _create_ready_source_snapshot(
            app=app,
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

        store = app.state.source_snapshot_object_store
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
    assert latest_version.runtime_metadata_json == {"language": "typescript"}
    assert latest_version.manifest_json == {
        "name": "support-agent",
        "sdk": "opencode",
        "entrypoint": "src/agent.ts:agent",
    }


def test_create_agent_rejects_pending_source_snapshot() -> None:
    app = build_test_app()
    archive_bytes = _build_archive_bytes()

    with TestClient(app) as client:
        reserve = client.post(
            "/v1/source-snapshots",
            headers={"Authorization": "Bearer test-api-key"},
            json=_build_reserve_payload(archive_bytes),
        )
        assert reserve.status_code == 201
        source_snapshot_id = reserve.json()["source_snapshot_id"]

        response = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "manifest": {
                    "name": "support-agent",
                    "sdk": "opencode",
                    "entrypoint": "src/agent.ts:agent",
                },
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


def test_publish_unknown_agent_does_not_create_version() -> None:
    app = build_test_app()
    archive_bytes = _build_archive_bytes()

    with TestClient(app) as client:
        source_snapshot_id = _create_ready_source_snapshot(
            app=app,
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


def test_inline_source_payload_is_rejected() -> None:
    app = build_test_app()
    archive_bytes = _build_archive_bytes()

    with TestClient(app) as client:
        response = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "manifest": {
                    "name": "support-agent",
                    "sdk": "opencode",
                    "entrypoint": "src/agent.ts:agent",
                },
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


def test_create_session_pins_version_active_at_creation_time() -> None:
    app = build_test_app()
    initial_archive = _build_archive_bytes()
    next_archive = _build_archive_bytes(suffix=b"// v2\n")

    with TestClient(app, base_url="https://dev-api.dari.dev") as client:
        initial_source_snapshot_id = _create_ready_source_snapshot(
            app=app,
            client=client,
            archive_bytes=initial_archive,
        )
        created = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "manifest": {
                    "name": "support-agent",
                    "sdk": "opencode",
                    "entrypoint": "src/agent.ts:agent",
                },
                "source_snapshot_id": initial_source_snapshot_id,
            },
        )
        assert created.status_code == 201
        created_payload = created.json()

        first_session = client.post(
            f"/v1/agents/{created_payload['id']}/sessions",
            headers={"Authorization": "Bearer test-api-key"},
        )

        next_source_snapshot_id = _create_ready_source_snapshot(
            app=app,
            client=client,
            archive_bytes=next_archive,
        )
        published = client.post(
            f"/v1/agents/{created_payload['id']}/versions",
            headers={"Authorization": "Bearer test-api-key"},
            json={"source_snapshot_id": next_source_snapshot_id},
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
    assert first_payload["last_message_id"] is None
    assert first_payload["last_message_status"] is None
    assert first_payload["created_at"].endswith("Z")
    assert second_payload["version_id"] == published_payload["version_id"]
    assert len(sessions) == 2
    assert sessions[0].version_id == created_payload["version_id"]
    assert sessions[0].last_message_id is None
    assert sessions[0].last_message_status is None
    assert sessions[1].version_id == published_payload["version_id"]


def test_create_session_returns_403_for_non_owner() -> None:
    app = build_test_app()
    archive_bytes = _build_archive_bytes()

    with TestClient(app) as client:
        source_snapshot_id = _create_ready_source_snapshot(
            app=app,
            client=client,
            archive_bytes=archive_bytes,
            api_key="owner-key",
        )
        created = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer owner-key"},
            json={
                "name": "support-agent",
                "manifest": {
                    "name": "support-agent",
                    "sdk": "opencode",
                    "entrypoint": "src/agent.ts:agent",
                },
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
