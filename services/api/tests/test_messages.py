from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.temporal import DisabledTemporalClient
from tests.helpers import (
    build_archive_bytes,
    build_test_client,
    create_ready_source_snapshot,
)


def test_create_message_enqueues_message_and_updates_session_summary() -> None:
    archive_bytes = build_archive_bytes()

    with build_test_client() as client:
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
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
                "source_snapshot_id": source_snapshot_id,
            },
        )
        assert created.status_code == 201

        session_created = client.post(
            f"/v1/agents/{created.json()['id']}/sessions",
            headers={"Authorization": "Bearer test-api-key"},
        )
        assert session_created.status_code == 201

        response = client.post(
            f"/v1/sessions/{session_created.json()['id']}/messages",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "parts": [{"type": "text", "text": "Summarize this ticket."}],
                "metadata": {"ticket_id": "T-1042"},
            },
        )
        session_response = client.get(
            f"/v1/sessions/{session_created.json()['id']}",
            headers={"Authorization": "Bearer test-api-key"},
        )

    assert response.status_code == 202
    assert response.json()["session_id"] == session_created.json()["id"]
    assert response.json()["sequence_number"] == 1
    assert response.json()["status"] == "queued"
    assert response.json()["metadata"] == {"ticket_id": "T-1042"}
    assert session_response.status_code == 200
    assert session_response.json()["last_message_id"] == response.json()["id"]
    assert session_response.json()["last_message_status"] == "queued"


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
    assert payload["sequence_number"] == 1
    assert payload["status"] == "completed"
    assert payload["parts"] == [{"type": "text", "text": "Summarize this ticket."}]
    assert payload["metadata"] == {"ticket_id": "T-1042"}
    assert payload["attempt"] == 1
    assert payload["output"]["parts"][0]["type"] == "text"
    assert "OpenAI Agents response:" in payload["output"]["parts"][0]["text"]
    assert payload["created_at"].endswith("Z")
    assert payload["completed_at"].endswith("Z")
    assert refreshed_session.json()["last_message_id"] == payload["id"]
    assert refreshed_session.json()["last_message_status"] == "completed"


def test_create_message_returns_403_for_non_owner() -> None:
    archive_bytes = build_archive_bytes()

    with build_test_client() as client:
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
                "manifest": {
                    "name": "support-agent",
                    "sdk": "opencode",
                    "entrypoint": "src/agent.ts:agent",
                },
                "source_snapshot_id": source_snapshot_id,
            },
        )
        assert created.status_code == 201

        session_created = client.post(
            f"/v1/agents/{created.json()['id']}/sessions",
            headers={"Authorization": "Bearer owner-key"},
        )
        assert session_created.status_code == 201

        response = client.post(
            f"/v1/sessions/{session_created.json()['id']}/messages",
            headers={"Authorization": "Bearer other-key"},
            json={"parts": [{"type": "text", "text": "hello"}]},
        )

    assert response.status_code == 403


def test_create_message_starts_or_signals_session_workflow(monkeypatch) -> None:
    archive_bytes = build_archive_bytes()
    connected_client = SimpleNamespace(name="temporal-client")
    start_or_signal = AsyncMock()

    async def fake_create_temporal_client(settings):  # noqa: ANN001
        return connected_client

    monkeypatch.setattr(
        "app.lifespan.create_temporal_client",
        fake_create_temporal_client,
    )
    monkeypatch.setattr(
        "app.routes.v1.messages.views.start_or_signal_session_workflow",
        start_or_signal,
    )

    with build_test_client(
        temporal_address="temporal.example:7233",
        temporal_namespace="agents",
    ) as client:
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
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
                "source_snapshot_id": source_snapshot_id,
            },
        )
        assert created.status_code == 201

        session_created = client.post(
            f"/v1/agents/{created.json()['id']}/sessions",
            headers={"Authorization": "Bearer test-api-key"},
        )
        assert session_created.status_code == 201

        response = client.post(
            f"/v1/sessions/{session_created.json()['id']}/messages",
            headers={"Authorization": "Bearer test-api-key"},
            json={"parts": [{"type": "text", "text": "hello"}]},
        )

    assert response.status_code == 202
    start_or_signal.assert_awaited_once()
    assert start_or_signal.await_args.args[0] is connected_client
    assert (
        start_or_signal.await_args.kwargs["session_id"] == session_created.json()["id"]
    )


def test_create_message_returns_503_when_temporal_is_not_configured(
    monkeypatch,
) -> None:
    archive_bytes = build_archive_bytes()

    async def fake_create_temporal_client(settings):  # noqa: ANN001
        return DisabledTemporalClient()

    monkeypatch.setattr(
        "app.lifespan.create_temporal_client",
        fake_create_temporal_client,
    )
    with build_test_client() as client:
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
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
                "source_snapshot_id": source_snapshot_id,
            },
        )
        assert created.status_code == 201

        session_created = client.post(
            f"/v1/agents/{created.json()['id']}/sessions",
            headers={"Authorization": "Bearer test-api-key"},
        )
        assert session_created.status_code == 201

        response = client.post(
            f"/v1/sessions/{session_created.json()['id']}/messages",
            headers={"Authorization": "Bearer test-api-key"},
            json={"parts": [{"type": "text", "text": "hello"}]},
        )
        session_response = client.get(
            f"/v1/sessions/{session_created.json()['id']}",
            headers={"Authorization": "Bearer test-api-key"},
        )

    assert response.status_code == 503
    assert response.json()["detail"] == "Temporal session execution is not configured."
    assert session_response.status_code == 200
    assert session_response.json()["last_message_id"] is None
    assert session_response.json()["last_message_status"] is None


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
