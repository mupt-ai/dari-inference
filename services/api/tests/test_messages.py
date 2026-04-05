from __future__ import annotations

import time

from tests.helpers import (
    build_archive_bytes,
    build_test_client,
    create_ready_source_snapshot,
)


def _create_openai_agent_and_session(client, bearer_token: str) -> tuple[str, str]:
    archive_bytes = build_archive_bytes()
    source_snapshot_id = create_ready_source_snapshot(
        client=client,
        archive_bytes=archive_bytes,
        api_key=bearer_token,
    )
    agent = client.post(
        "/v1/agents",
        headers={"Authorization": f"Bearer {bearer_token}"},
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
        headers={"Authorization": f"Bearer {bearer_token}"},
    ).json()
    return agent["id"], session["id"]


def _wait_for_session_status(client, session_id: str, expected_status: str) -> dict:
    for _ in range(50):
        response = client.get(
            f"/v1/sessions/{session_id}",
            headers={"Authorization": "Bearer test-api-key"},
        )
        assert response.status_code == 200
        payload = response.json()
        if payload["last_message_status"] == expected_status:
            return payload
        time.sleep(0.01)
    raise AssertionError(
        f"Session {session_id} did not reach last_message_status={expected_status!r}."
    )


def test_send_message_sync_returns_terminal_message_record_inline() -> None:
    with build_test_client() as client:
        _, session_id = _create_openai_agent_and_session(client, "test-api-key")

        response = client.post(
            f"/v1/sessions/{session_id}/messages/sync",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "parts": [{"type": "text", "text": "Summarize this ticket."}],
                "metadata": {"ticket_id": "T-1042"},
            },
        )
        refreshed_session = client.get(
            f"/v1/sessions/{session_id}",
            headers={"Authorization": "Bearer test-api-key"},
        )

    payload = response.json()
    assert response.status_code == 200
    assert payload["id"].startswith("msg_")
    assert payload["session_id"] == session_id
    assert payload["status"] == "completed"
    assert payload["attempt"] == 1
    assert payload["output"]["parts"][0]["type"] == "text"
    assert "OpenAI Agents response:" in payload["output"]["parts"][0]["text"]
    assert payload["created_at"].endswith("Z")
    assert payload["completed_at"].endswith("Z")
    assert refreshed_session.json()["last_message_id"] == payload["id"]
    assert refreshed_session.json()["last_message_status"] == "completed"


def test_send_message_sync_returns_403_for_non_owner() -> None:
    with build_test_client() as client:
        _, session_id = _create_openai_agent_and_session(client, "owner-key")

        response = client.post(
            f"/v1/sessions/{session_id}/messages/sync",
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


def test_send_message_async_returns_202_with_location_and_retry_after() -> None:
    with build_test_client() as client:
        _, session_id = _create_openai_agent_and_session(client, "test-api-key")

        response = client.post(
            f"/v1/sessions/{session_id}/messages",
            headers={"Authorization": "Bearer test-api-key"},
            json={"parts": [{"type": "text", "text": "hello from async"}]},
        )
        payload = response.json()
        refreshed_session = _wait_for_session_status(client, session_id, "completed")

    assert response.status_code == 202
    assert payload["id"].startswith("msg_")
    assert payload["session_id"] == session_id
    assert payload["status"] == "queued"
    assert payload["attempt"] == 1
    assert payload["output"] is None
    assert payload["created_at"].endswith("Z")
    assert payload["completed_at"] is None
    assert response.headers["Location"].endswith(
        f"/v1/sessions/{session_id}/messages/{payload['id']}"
    )
    assert response.headers["Retry-After"] == "1"
    assert refreshed_session["last_message_id"] == payload["id"]
    assert refreshed_session["last_message_status"] == "completed"


def test_send_message_async_returns_404_for_unknown_session() -> None:
    with build_test_client() as client:
        response = client.post(
            "/v1/sessions/sess_missing/messages",
            headers={"Authorization": "Bearer test-api-key"},
            json={"parts": [{"type": "text", "text": "hello"}]},
        )

    assert response.status_code == 404
    assert response.json()["detail"] == "Unknown session 'sess_missing'."
