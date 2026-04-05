from __future__ import annotations

from tests.helpers import (
    build_archive_bytes,
    build_test_client,
    create_ready_source_snapshot,
)


def test_send_message_sync_returns_terminal_message_record_inline() -> None:
    archive_bytes = build_archive_bytes()

    with build_test_client() as client:
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        agent = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "manifest": {
                    "name": "support-agent",
                    "sdk": "openai-agents",
                    "entrypoint": "agent.py:agent",
                },
                "source_snapshot_id": source_snapshot_id,
            },
        ).json()
        session = client.post(
            f"/v1/agents/{agent['id']}/sessions",
            headers={"Authorization": "Bearer test-api-key"},
        ).json()

        response = client.post(
            f"/v1/sessions/{session['id']}/messages/sync",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "parts": [{"type": "text", "text": "Summarize this ticket."}],
                "metadata": {"ticket_id": "T-1042"},
            },
        )
        refreshed_session = client.get(
            f"/v1/sessions/{session['id']}",
            headers={"Authorization": "Bearer test-api-key"},
        )

    payload = response.json()
    assert response.status_code == 200
    assert payload["id"].startswith("msg_")
    assert payload["session_id"] == session["id"]
    assert payload["status"] == "completed"
    assert payload["attempt"] == 1
    assert payload["output"]["parts"][0]["type"] == "text"
    assert "OpenAI Agents response:" in payload["output"]["parts"][0]["text"]
    assert payload["created_at"].endswith("Z")
    assert payload["completed_at"].endswith("Z")
    assert refreshed_session.json()["last_message_id"] == payload["id"]
    assert refreshed_session.json()["last_message_status"] == "completed"


def test_send_message_sync_returns_403_for_non_owner() -> None:
    archive_bytes = build_archive_bytes()

    with build_test_client() as client:
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
            api_key="owner-key",
        )
        agent = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer owner-key"},
            json={
                "name": "support-agent",
                "manifest": {
                    "name": "support-agent",
                    "sdk": "openai-agents",
                    "entrypoint": "agent.py:agent",
                },
                "source_snapshot_id": source_snapshot_id,
            },
        ).json()
        session = client.post(
            f"/v1/agents/{agent['id']}/sessions",
            headers={"Authorization": "Bearer owner-key"},
        ).json()

        response = client.post(
            f"/v1/sessions/{session['id']}/messages/sync",
            headers={"Authorization": "Bearer other-key"},
            json={"parts": [{"type": "text", "text": "hello"}]},
        )

    assert response.status_code == 403


def test_send_message_sync_returns_404_for_unknown_session() -> None:
    with build_test_client() as client:
        response = client.post(
            "/v1/sessions/sess_missing/messages/sync",
            headers={"Authorization": "Bearer test-api-key"},
            json={"parts": [{"type": "text", "text": "hello"}]},
        )

    assert response.status_code == 404
    assert response.json()["detail"] == "Unknown session 'sess_missing'."
