from __future__ import annotations

import logging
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


def test_create_message_returns_202_when_temporal_wakeup_fails_after_enqueue(
    monkeypatch,
    caplog,
) -> None:
    archive_bytes = build_archive_bytes()
    connected_client = SimpleNamespace(name="temporal-client")

    async def fake_create_temporal_client(settings):  # noqa: ANN001
        return connected_client

    async def fail_start_or_signal(*args, **kwargs):  # noqa: ANN002, ANN003
        raise RuntimeError("temporal unauthorized")

    monkeypatch.setattr(
        "app.lifespan.create_temporal_client",
        fake_create_temporal_client,
    )
    monkeypatch.setattr(
        "app.routes.v1.messages.views.start_or_signal_session_workflow",
        fail_start_or_signal,
    )
    caplog.set_level(logging.ERROR)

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

    assert response.status_code == 202
    assert response.json()["status"] == "queued"
    assert session_response.status_code == 200
    assert session_response.json()["last_message_id"] == response.json()["id"]
    assert session_response.json()["last_message_status"] == "queued"
    error_logs = [
        record
        for record in caplog.records
        if record.name == "dari.api.messages"
        and record.message == "message.session_workflow_wakeup_failed"
    ]
    assert error_logs
    assert getattr(error_logs[-1], "session_id", None) == session_created.json()["id"]
    assert getattr(error_logs[-1], "message_id", None) == response.json()["id"]


def test_create_message_returns_404_for_unknown_session() -> None:
    with build_test_client() as client:
        response = client.post(
            "/v1/sessions/sess_missing/messages",
            headers={"Authorization": "Bearer test-api-key"},
            json={"parts": [{"type": "text", "text": "hello"}]},
        )

    assert response.status_code == 404
    assert response.json()["detail"] == "Unknown session 'sess_missing'."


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


def test_get_message_returns_the_enqueued_message_record() -> None:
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

        queued = client.post(
            f"/v1/sessions/{session_created.json()['id']}/messages",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "parts": [{"type": "text", "text": "poll me"}],
                "metadata": {"source": "ticket"},
            },
        )

        response = client.get(
            f"/v1/sessions/{session_created.json()['id']}/messages/{queued.json()['id']}",
            headers={"Authorization": "Bearer test-api-key"},
        )

    assert queued.status_code == 202
    assert response.status_code == 200
    assert response.json() == queued.json()
    assert response.json()["status"] == "queued"
    assert response.json()["parts"] == [{"type": "text", "text": "poll me"}]
    assert response.json()["metadata"] == {"source": "ticket"}


def test_get_message_returns_403_for_non_owner() -> None:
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

        queued = client.post(
            f"/v1/sessions/{session_created.json()['id']}/messages",
            headers={"Authorization": "Bearer owner-key"},
            json={"parts": [{"type": "text", "text": "secret"}]},
        )

        response = client.get(
            f"/v1/sessions/{session_created.json()['id']}/messages/{queued.json()['id']}",
            headers={"Authorization": "Bearer other-key"},
        )

    assert queued.status_code == 202
    assert response.status_code == 403


def test_get_message_returns_404_for_unknown_or_mismatched_message() -> None:
    archive_bytes = build_archive_bytes()

    with build_test_client() as client:
        first_source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        first_agent = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "manifest": {
                    "name": "support-agent",
                    "sdk": "opencode",
                    "entrypoint": "src/agent.ts:agent",
                },
                "source_snapshot_id": first_source_snapshot_id,
            },
        )
        assert first_agent.status_code == 201
        first_session = client.post(
            f"/v1/agents/{first_agent.json()['id']}/sessions",
            headers={"Authorization": "Bearer test-api-key"},
        )
        assert first_session.status_code == 201

        second_source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        second_agent = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent-2",
                "manifest": {
                    "name": "support-agent-2",
                    "sdk": "opencode",
                    "entrypoint": "src/agent.ts:agent",
                },
                "source_snapshot_id": second_source_snapshot_id,
            },
        )
        assert second_agent.status_code == 201
        second_session = client.post(
            f"/v1/agents/{second_agent.json()['id']}/sessions",
            headers={"Authorization": "Bearer test-api-key"},
        )
        assert second_session.status_code == 201

        queued = client.post(
            f"/v1/sessions/{first_session.json()['id']}/messages",
            headers={"Authorization": "Bearer test-api-key"},
            json={"parts": [{"type": "text", "text": "hello"}]},
        )
        missing = client.get(
            f"/v1/sessions/{first_session.json()['id']}/messages/msg_missing",
            headers={"Authorization": "Bearer test-api-key"},
        )
        mismatched = client.get(
            f"/v1/sessions/{second_session.json()['id']}/messages/{queued.json()['id']}",
            headers={"Authorization": "Bearer test-api-key"},
        )

    assert queued.status_code == 202
    assert missing.status_code == 404
    assert missing.json()["detail"] == (
        f"Unknown message 'msg_missing' for session '{first_session.json()['id']}'."
    )
    assert mismatched.status_code == 404
    assert mismatched.json()["detail"] == (
        "Unknown message "
        f"'{queued.json()['id']}' for session '{second_session.json()['id']}'."
    )
