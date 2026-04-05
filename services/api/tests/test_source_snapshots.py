from __future__ import annotations

import asyncio
import hashlib

from fastapi.testclient import TestClient

from agent_host.execution import InMemorySourceSnapshotObjectStore
from tests.helpers import build_test_app


def _build_reserve_payload(archive_bytes: bytes) -> dict[str, object]:
    return {
        "format": "tar.gz",
        "sha256": hashlib.sha256(archive_bytes).hexdigest(),
        "size_bytes": len(archive_bytes),
        "metadata": {"commit_sha": "deadbeef"},
    }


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
    assert payload["upload_url"].startswith("memory://upload/")
    assert payload["upload_headers"] == {}
    assert payload["status"] == "pending_upload"
    assert payload["expires_at"]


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

        store = app.state.source_snapshot_object_store
        assert isinstance(store, InMemorySourceSnapshotObjectStore)
        asyncio.run(store.upload_bytes(created_payload["upload_url"], archive_bytes))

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

        store = app.state.source_snapshot_object_store
        assert isinstance(store, InMemorySourceSnapshotObjectStore)
        asyncio.run(store.upload_bytes(created_payload["upload_url"], b"654321"))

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
