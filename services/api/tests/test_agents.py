from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import tarfile

from fastapi.testclient import TestClient
from sqlalchemy import select

from agent_host.db import Agent, SourceSnapshot, Version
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


def _build_upload_payload(archive_bytes: bytes) -> dict[str, object]:
    return {
        "type": "upload",
        "format": "tar.gz",
        "sha256": hashlib.sha256(archive_bytes).hexdigest(),
        "size_bytes": len(archive_bytes),
        "file_count": 1,
        "bundle_base64": base64.b64encode(archive_bytes).decode("ascii"),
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


def test_create_agent_persists_uploaded_source_snapshot_and_active_version() -> None:
    app = build_test_app()
    archive_bytes = _build_archive_bytes()

    with TestClient(app, base_url="https://dev-api.dari.dev") as client:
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
                "source": _build_upload_payload(archive_bytes),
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
                "source": _build_upload_payload(initial_archive),
                "runtime_metadata": {"language": "typescript"},
            },
        )
        assert created.status_code == 201
        created_payload = created.json()

        published = client.post(
            f"/v1/agents/{created_payload['id']}/versions",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "source": _build_upload_payload(next_archive),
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


def test_create_agent_rejects_mismatched_source_checksum() -> None:
    app = build_test_app()
    archive_bytes = _build_archive_bytes()
    source_payload = _build_upload_payload(archive_bytes)
    source_payload["sha256"] = "0" * 64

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
                "source": source_payload,
            },
        )

        assert response.status_code == 400
        assert (
            response.json()["detail"]
            == "source.sha256 did not match the decoded bundle checksum"
        )

        store = app.state.source_snapshot_object_store
        assert isinstance(store, InMemorySourceSnapshotObjectStore)
        assert store._objects == {}


def test_publish_unknown_agent_does_not_persist_uploaded_snapshot() -> None:
    app = build_test_app()
    archive_bytes = _build_archive_bytes()

    with TestClient(app) as client:
        response = client.post(
            "/v1/agents/agt_missing/versions",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "source": _build_upload_payload(archive_bytes),
            },
        )

        assert response.status_code == 404

        store = app.state.source_snapshot_object_store
        assert isinstance(store, InMemorySourceSnapshotObjectStore)
        assert store._objects == {}

        agent, versions, snapshots = asyncio.run(_load_agent_state(app, "agt_missing"))

    assert agent is None
    assert versions == []
    assert snapshots == []
