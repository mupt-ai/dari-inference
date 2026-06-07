from __future__ import annotations

import asyncio
import hashlib

from fastapi.testclient import TestClient

from agent_host.db import SourceSnapshot
from agent_host.execution import InMemorySourceSnapshotObjectStore
from tests.helpers import (
    build_archive_bytes,
    build_test_app,
    ensure_test_manifest_sandbox_credential,
)

_MANIFEST_SANDBOX = {"provider": "e2b", "provider_api_key_secret": "E2B_API_KEY"}


def _build_reserve_payload(archive_bytes: bytes) -> dict[str, object]:
    return {
        "format": "tar.gz",
        "sha256": hashlib.sha256(archive_bytes).hexdigest(),
        "size_bytes": len(archive_bytes),
        "metadata": {"commit_sha": "deadbeef"},
    }


def _create_ready_source_snapshot(
    *,
    app,
    client: TestClient,
    archive_bytes: bytes,
) -> dict[str, object]:
    created = client.post(
        "/v1/source-snapshots",
        headers={"Authorization": "Bearer test-api-key"},
        json=_build_reserve_payload(archive_bytes),
    )
    assert created.status_code == 201
    created_payload = created.json()

    upload = client.put(created_payload["upload_url"], content=archive_bytes)
    assert upload.status_code == 200

    finalized = client.post(
        f"/v1/source-snapshots/{created_payload['source_snapshot_id']}/finalize",
        headers={"Authorization": "Bearer test-api-key"},
    )
    assert finalized.status_code == 200
    assert finalized.json()["status"] == "ready"
    return created_payload


async def _load_source_snapshot(app, source_snapshot_id: str) -> SourceSnapshot | None:
    async with app.state.db_session_factory() as session:
        return await session.get(SourceSnapshot, source_snapshot_id)


def test_create_source_snapshot_returns_signed_upload_instructions() -> None:
    app = build_test_app()

    with TestClient(app) as client:
        response = client.post(
            "/v1/source-snapshots",
            headers={"Authorization": "Bearer test-api-key"},
            json=_build_reserve_payload(b"123456"),
        )

    assert response.status_code == 201
    payload = response.json()
    assert payload["source_snapshot_id"].startswith("src_")
    assert payload["upload_url"].startswith("http://testserver/_dev/object-upload/")
    assert payload["upload_headers"] == {}
    assert payload["status"] == "pending_upload"
    assert payload["expires_at"]


def test_source_snapshot_upload_url_is_single_use_and_size_checked() -> None:
    app = build_test_app()
    archive_bytes = b"123456"

    with TestClient(app) as client:
        created = client.post(
            "/v1/source-snapshots",
            headers={"Authorization": "Bearer test-api-key"},
            json=_build_reserve_payload(archive_bytes),
        )
        assert created.status_code == 201
        upload_url = created.json()["upload_url"]

        too_large = client.put(upload_url, content=archive_bytes + b"x")
        assert too_large.status_code == 413

        ok = client.put(upload_url, content=archive_bytes)
        assert ok.status_code == 200
        reused = client.put(upload_url, content=archive_bytes)
        assert reused.status_code == 404


def test_finalize_source_snapshot_marks_uploaded_bundle_ready() -> None:
    app = build_test_app()
    archive_bytes = b"123456"

    with TestClient(app) as client:
        created = client.post(
            "/v1/source-snapshots",
            headers={"Authorization": "Bearer test-api-key"},
            json=_build_reserve_payload(archive_bytes),
        )
        assert created.status_code == 201
        created_payload = created.json()

        upload = client.put(created_payload["upload_url"], content=archive_bytes)
        assert upload.status_code == 200

        finalized = client.post(
            f"/v1/source-snapshots/{created_payload['source_snapshot_id']}/finalize",
            headers={"Authorization": "Bearer test-api-key"},
        )

    assert finalized.status_code == 200
    assert finalized.json() == {
        "failure_reason": None,
        "source_snapshot_id": created_payload["source_snapshot_id"],
        "status": "ready",
    }


def test_finalize_source_snapshot_reports_missing_upload() -> None:
    app = build_test_app()

    with TestClient(app) as client:
        created = client.post(
            "/v1/source-snapshots",
            headers={"Authorization": "Bearer test-api-key"},
            json=_build_reserve_payload(b"123456"),
        )
        assert created.status_code == 201
        created_payload = created.json()

        finalized = client.post(
            f"/v1/source-snapshots/{created_payload['source_snapshot_id']}/finalize",
            headers={"Authorization": "Bearer test-api-key"},
        )

    assert finalized.status_code == 200
    assert finalized.json() == {
        "failure_reason": "Uploaded archive not found in object storage.",
        "source_snapshot_id": created_payload["source_snapshot_id"],
        "status": "failed",
    }


def test_finalize_source_snapshot_reports_checksum_mismatch() -> None:
    app = build_test_app()

    with TestClient(app) as client:
        created = client.post(
            "/v1/source-snapshots",
            headers={"Authorization": "Bearer test-api-key"},
            json=_build_reserve_payload(b"123456"),
        )
        assert created.status_code == 201
        created_payload = created.json()

        upload = client.put(created_payload["upload_url"], content=b"654321")
        assert upload.status_code == 200

        finalized = client.post(
            f"/v1/source-snapshots/{created_payload['source_snapshot_id']}/finalize",
            headers={"Authorization": "Bearer test-api-key"},
        )

    assert finalized.status_code == 200
    assert finalized.json() == {
        "failure_reason": "Uploaded archive checksum did not match.",
        "source_snapshot_id": created_payload["source_snapshot_id"],
        "status": "failed",
    }


def test_get_source_snapshot_manifest_returns_parsed_manifest() -> None:
    app = build_test_app()
    archive_bytes = build_archive_bytes(sandbox=_MANIFEST_SANDBOX)

    with TestClient(app) as client:
        created_payload = _create_ready_source_snapshot(
            app=app,
            client=client,
            archive_bytes=archive_bytes,
        )

        response = client.get(
            f"/v1/source-snapshots/{created_payload['source_snapshot_id']}/manifest",
            headers={"Authorization": "Bearer test-api-key"},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["source_snapshot_id"] == created_payload["source_snapshot_id"]
    assert payload["manifest"]["name"] == "support-agent"
    assert payload["manifest"]["harness"] == {
        "kind": "pi",
        "protocol": "dari-runtime-v1",
    }
    assert payload["system_prompt"] == "You are a managed API test bundle.\n"


def test_get_source_snapshot_manifest_rechecks_snapshot_integrity() -> None:
    app = build_test_app()
    archive_bytes = build_archive_bytes(sandbox=_MANIFEST_SANDBOX)
    tampered = archive_bytes[:-1] + (b"0" if archive_bytes[-1:] != b"0" else b"1")

    with TestClient(app) as client:
        created_payload = _create_ready_source_snapshot(
            app=app,
            client=client,
            archive_bytes=archive_bytes,
        )
        store = app.state.object_store
        assert isinstance(store, InMemorySourceSnapshotObjectStore)
        snapshot = asyncio.run(
            _load_source_snapshot(app, created_payload["source_snapshot_id"])
        )
        assert snapshot is not None
        asyncio.run(
            store.write_object(
                bucket=snapshot.bucket,
                object_key=snapshot.object_key,
                content_type="application/gzip",
                payload=tampered,
            )
        )

        response = client.get(
            f"/v1/source-snapshots/{created_payload['source_snapshot_id']}/manifest",
            headers={"Authorization": "Bearer test-api-key"},
        )

    assert response.status_code == 400
    assert "integrity" in response.json()["detail"]


def test_get_source_snapshot_manifest_reports_validation_errors() -> None:
    app = build_test_app()
    archive_bytes = build_archive_bytes(
        sandbox=_MANIFEST_SANDBOX,
        secrets=["openai_api_key"],
    )

    with TestClient(app) as client:
        created_payload = _create_ready_source_snapshot(
            app=app,
            client=client,
            archive_bytes=archive_bytes,
        )

        response = client.get(
            f"/v1/source-snapshots/{created_payload['source_snapshot_id']}/manifest",
            headers={"Authorization": "Bearer test-api-key"},
        )

    assert response.status_code == 400
    assert "secrets" in response.json()["detail"]


def test_get_source_snapshot_manifest_rejects_pending_snapshot() -> None:
    app = build_test_app()

    with TestClient(app) as client:
        created = client.post(
            "/v1/source-snapshots",
            headers={"Authorization": "Bearer test-api-key"},
            json=_build_reserve_payload(b"123456"),
        )
        assert created.status_code == 201
        created_payload = created.json()

        response = client.get(
            f"/v1/source-snapshots/{created_payload['source_snapshot_id']}/manifest",
            headers={"Authorization": "Bearer test-api-key"},
        )

    assert response.status_code == 400
    assert "not ready" in response.json()["detail"]


def test_delete_source_snapshot_removes_unreferenced_ready_snapshot() -> None:
    app = build_test_app()
    archive_bytes = b"123456"

    with TestClient(app) as client:
        created_payload = _create_ready_source_snapshot(
            app=app,
            client=client,
            archive_bytes=archive_bytes,
        )

        deleted = client.delete(
            f"/v1/source-snapshots/{created_payload['source_snapshot_id']}",
            headers={"Authorization": "Bearer test-api-key"},
        )

        store = app.state.object_store
        assert isinstance(store, InMemorySourceSnapshotObjectStore)
        snapshot = asyncio.run(
            _load_source_snapshot(app, created_payload["source_snapshot_id"])
        )

    assert deleted.status_code == 204
    assert snapshot is None
    assert store._objects == {}


def test_delete_source_snapshot_rejects_referenced_ready_snapshot() -> None:
    app = build_test_app()
    archive_bytes = build_archive_bytes(sandbox=_MANIFEST_SANDBOX)

    with TestClient(app) as client:
        ensure_test_manifest_sandbox_credential(client.app)
        created_payload = _create_ready_source_snapshot(
            app=app,
            client=client,
            archive_bytes=archive_bytes,
        )

        created_agent = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "source_snapshot_id": created_payload["source_snapshot_id"],
            },
        )
        assert created_agent.status_code == 201

        deleted = client.delete(
            f"/v1/source-snapshots/{created_payload['source_snapshot_id']}",
            headers={"Authorization": "Bearer test-api-key"},
        )

        store = app.state.object_store
        assert isinstance(store, InMemorySourceSnapshotObjectStore)
        snapshot = asyncio.run(
            _load_source_snapshot(app, created_payload["source_snapshot_id"])
        )

    assert deleted.status_code == 409
    assert "already referenced by version" in deleted.json()["detail"]
    assert snapshot is not None
    assert list(store._objects.values()) == [archive_bytes]
