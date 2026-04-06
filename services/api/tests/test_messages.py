from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.temporal import DisabledTemporalClient
from tests.helpers import (
    build_archive_bytes,
    build_test_client,
    create_ready_source_snapshot,
)


def _create_agent_and_session(client, api_key: str) -> str:
    archive_bytes = build_archive_bytes()
    source_snapshot_id = create_ready_source_snapshot(
        client=client,
        archive_bytes=archive_bytes,
        api_key=api_key,
    )
    created = client.post(
        "/v1/agents",
        headers={"Authorization": f"Bearer {api_key}"},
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
        headers={"Authorization": f"Bearer {api_key}"},
    )
    assert session_created.status_code == 201
    return session_created.json()["id"]


def test_create_message_returns_202_and_updates_session_summary() -> None:
    with build_test_client() as client:
        session_id = _create_agent_and_session(client, "test-api-key")

        response = client.post(
            f"/v1/sessions/{session_id}/messages",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "parts": [{"type": "text", "text": "Summarize this ticket."}],
                "metadata": {"ticket_id": "T-1042"},
            },
        )
        session_response = client.get(
            f"/v1/sessions/{session_id}",
            headers={"Authorization": "Bearer test-api-key"},
        )

    payload = response.json()
    assert response.status_code == 202
    assert payload["session_id"] == session_id
    assert payload["sequence_number"] == 1
    assert payload["parts"] == [{"type": "text", "text": "Summarize this ticket."}]
    assert payload["metadata"] == {"ticket_id": "T-1042"}
    assert payload["status"] == "queued"
    assert payload["attempt"] == 1
    assert payload["output"] is None
    assert payload["created_at"].endswith("Z")
    assert payload["completed_at"] is None
    assert session_response.status_code == 200
    assert session_response.json()["last_message_id"] == payload["id"]
    assert session_response.json()["last_message_status"] == "queued"


def test_create_message_returns_403_for_non_owner() -> None:
    with build_test_client() as client:
        session_id = _create_agent_and_session(client, "owner-key")

        response = client.post(
            f"/v1/sessions/{session_id}/messages",
            headers={"Authorization": "Bearer other-key"},
            json={"parts": [{"type": "text", "text": "hello"}]},
        )

    assert response.status_code == 403


def test_create_message_returns_404_for_unknown_session() -> None:
    with build_test_client() as client:
        response = client.post(
            "/v1/sessions/sess_missing/messages",
            headers={"Authorization": "Bearer test-api-key"},
            json={"parts": [{"type": "text", "text": "hello"}]},
        )

    assert response.status_code == 404
    assert response.json()["detail"] == "Unknown session 'sess_missing'."


def test_create_message_starts_or_signals_session_workflow(monkeypatch) -> None:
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
        session_id = _create_agent_and_session(client, "test-api-key")

        response = client.post(
            f"/v1/sessions/{session_id}/messages",
            headers={"Authorization": "Bearer test-api-key"},
            json={"parts": [{"type": "text", "text": "hello"}]},
        )

    assert response.status_code == 202
    start_or_signal.assert_awaited_once()
    assert start_or_signal.await_args.args[0] is connected_client
    assert start_or_signal.await_args.kwargs["session_id"] == session_id


def test_create_message_returns_503_when_temporal_is_not_configured(
    monkeypatch,
) -> None:
    async def fake_create_temporal_client(settings):  # noqa: ANN001
        return DisabledTemporalClient()

    monkeypatch.setattr(
        "app.lifespan.create_temporal_client",
        fake_create_temporal_client,
    )

    with build_test_client() as client:
        session_id = _create_agent_and_session(client, "test-api-key")

        response = client.post(
            f"/v1/sessions/{session_id}/messages",
            headers={"Authorization": "Bearer test-api-key"},
            json={"parts": [{"type": "text", "text": "hello"}]},
        )
        session_response = client.get(
            f"/v1/sessions/{session_id}",
            headers={"Authorization": "Bearer test-api-key"},
        )

    assert response.status_code == 503
    assert response.json()["detail"] == "Temporal session execution is not configured."
    assert session_response.status_code == 200
    assert session_response.json()["last_message_id"] is None
    assert session_response.json()["last_message_status"] is None
