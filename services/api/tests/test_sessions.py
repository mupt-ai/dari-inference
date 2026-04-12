from __future__ import annotations

from tests.helpers import (
    build_archive_bytes,
    build_manifest_payload,
    build_test_client,
    create_ready_source_snapshot,
    ensure_test_execution_backend,
)


def test_get_session_returns_the_stored_session_record() -> None:
    archive_bytes = build_archive_bytes()

    with build_test_client() as client:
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

        session_created = client.post(
            f"/v1/agents/{created_payload['id']}/sessions",
            headers={"Authorization": "Bearer test-api-key"},
        )
        assert session_created.status_code == 201
        session_payload = session_created.json()

        response = client.get(
            f"/v1/sessions/{session_payload['id']}",
            headers={"Authorization": "Bearer test-api-key"},
        )

    assert response.status_code == 200
    assert response.json() == session_payload


def test_get_session_returns_403_for_non_owner() -> None:
    archive_bytes = build_archive_bytes()

    with build_test_client() as client:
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

        session_created = client.post(
            f"/v1/agents/{created_payload['id']}/sessions",
            headers={"Authorization": "Bearer owner-key"},
        )
        assert session_created.status_code == 201
        session_payload = session_created.json()

        response = client.get(
            f"/v1/sessions/{session_payload['id']}",
            headers={"Authorization": "Bearer other-key"},
        )

    assert response.status_code == 403


def test_get_session_returns_404_for_unknown_session() -> None:
    with build_test_client() as client:
        response = client.get(
            "/v1/sessions/sess_missing",
            headers={"Authorization": "Bearer test-api-key"},
        )

    assert response.status_code == 404
