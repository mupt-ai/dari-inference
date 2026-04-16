from __future__ import annotations

import json
import logging
from unittest.mock import AsyncMock

from app.temporal import DisabledTemporalClient
from tests.helpers import (
    build_archive_bytes,
    build_manifest_payload,
    build_test_client,
    create_ready_source_snapshot,
    ensure_test_manifest_sandbox_credential,
)

_MANIFEST_SANDBOX = {"provider": "e2b", "provider_api_key_secret": "E2B_API_KEY"}


def _parse_sse_events(body: str) -> list[tuple[str, str, dict[str, object]]]:
    events: list[tuple[str, str, dict[str, object]]] = []
    for chunk in body.strip().split("\n\n"):
        if not chunk.strip():
            continue
        event_id = ""
        event_type = ""
        data: dict[str, object] = {}
        for line in chunk.splitlines():
            if line.startswith("id: "):
                event_id = line.removeprefix("id: ")
            elif line.startswith("event: "):
                event_type = line.removeprefix("event: ")
            elif line.startswith("data: "):
                data = json.loads(line.removeprefix("data: "))
        events.append((event_id, event_type, data))
    return events


def _create_session(
    client,
    *,
    api_key: str = "test-api-key",
    harness: str = "pi",
) -> dict[str, object]:
    ensure_test_manifest_sandbox_credential(client.app, api_key=api_key)
    source_snapshot_id = create_ready_source_snapshot(
        client=client,
        archive_bytes=build_archive_bytes(harness=harness, sandbox=_MANIFEST_SANDBOX),
        api_key=api_key,
    )
    created = client.post(
        "/v1/agents",
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "name": "support-agent",
            "manifest": build_manifest_payload(
                harness=harness, sandbox=_MANIFEST_SANDBOX
            ),
            "source_snapshot_id": source_snapshot_id,
        },
    )
    assert created.status_code == 201

    session_created = client.post(
        f"/v1/agents/{created.json()['id']}/sessions",
        headers={"Authorization": f"Bearer {api_key}"},
    )
    assert session_created.status_code == 201
    return session_created.json()


def _send_user_message_event(
    client,
    *,
    session_id: str,
    api_key: str = "test-api-key",
    content: list[dict[str, object]] | None = None,
    metadata: dict[str, object] | None = None,
):
    return client.post(
        f"/v1/sessions/{session_id}/events",
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "events": [
                {
                    "type": "user.message",
                    "content": content
                    or [{"type": "text", "text": "Summarize this ticket."}],
                    "metadata": metadata,
                }
            ]
        },
    )


def test_send_session_events_creates_user_message_event_and_updates_session_summary(
    monkeypatch,
) -> None:
    start_or_signal = AsyncMock()
    monkeypatch.setattr(
        "app.routes.v1.sessions.views.start_or_signal_session_workflow",
        start_or_signal,
    )

    with build_test_client() as client:
        session = _create_session(client)

        response = _send_user_message_event(
            client,
            session_id=session["id"],
            metadata={"ticket_id": "T-1042"},
        )
        session_response = client.get(
            f"/v1/sessions/{session['id']}",
            headers={"Authorization": "Bearer test-api-key"},
        )
        messages_response = client.get(
            f"/v1/sessions/{session['id']}/messages",
            headers={"Authorization": "Bearer test-api-key"},
        )

    assert response.status_code == 202
    payload = response.json()
    assert payload["events"][0]["type"] == "user.message"
    assert payload["events"][0]["message_id"].startswith("msg_")
    assert (
        payload["events"][0]["data"]["message_id"] == payload["events"][0]["message_id"]
    )
    assert payload["events"][0]["data"]["content"] == [
        {"type": "text", "text": "Summarize this ticket."}
    ]
    assert payload["events"][0]["data"]["metadata"] == {"ticket_id": "T-1042"}
    assert session_response.status_code == 200
    assert session_response.json()["status"] == "running"
    assert (
        session_response.json()["last_message_id"] == payload["events"][0]["message_id"]
    )
    assert session_response.json()["last_message_status"] == "queued"
    assert messages_response.status_code == 200
    assert len(messages_response.json()["messages"]) == 1
    assert messages_response.json()["messages"][0]["status"] == "queued"
    assert messages_response.json()["messages"][0]["metadata"] == {
        "ticket_id": "T-1042"
    }
    start_or_signal.assert_awaited_once()


def test_send_session_events_returns_403_for_non_owner() -> None:
    with build_test_client() as client:
        session = _create_session(client, api_key="owner-key")

        response = _send_user_message_event(
            client,
            session_id=session["id"],
            api_key="other-key",
        )

    assert response.status_code == 403


def test_send_session_events_returns_404_for_unknown_session() -> None:
    with build_test_client() as client:
        response = _send_user_message_event(
            client,
            session_id="sess_missing",
        )

    assert response.status_code == 404
    assert response.json()["detail"] == "Unknown session 'sess_missing'."


def test_send_session_events_validates_unknown_file_reference() -> None:
    with build_test_client() as client:
        session = _create_session(client)

        response = _send_user_message_event(
            client,
            session_id=session["id"],
            content=[{"type": "file", "file_id": "file_missing"}],
        )

    assert response.status_code == 404
    assert response.json()["detail"] == "Unknown file 'file_missing'."


def test_send_session_events_validates_file_ownership() -> None:
    with build_test_client() as client:
        session = _create_session(client, api_key="owner-key")
        uploaded = client.post(
            "/v1/files",
            headers={"Authorization": "Bearer other-key"},
            files={"file": ("ticket.txt", b"secret", "text/plain")},
        )
        assert uploaded.status_code == 201

        response = _send_user_message_event(
            client,
            session_id=session["id"],
            api_key="owner-key",
            content=[{"type": "file", "file_id": uploaded.json()["id"]}],
        )

    assert response.status_code == 403


def test_send_session_events_returns_202_when_temporal_wakeup_fails_after_append(
    monkeypatch,
    caplog,
) -> None:
    async def fail_start_or_signal(*args, **kwargs):  # noqa: ANN002, ANN003
        raise RuntimeError("temporal unauthorized")

    monkeypatch.setattr(
        "app.routes.v1.sessions.views.start_or_signal_session_workflow",
        fail_start_or_signal,
    )
    caplog.set_level(logging.ERROR)

    with build_test_client() as client:
        session = _create_session(client)

        response = _send_user_message_event(client, session_id=session["id"])
        session_response = client.get(
            f"/v1/sessions/{session['id']}",
            headers={"Authorization": "Bearer test-api-key"},
        )
        messages_response = client.get(
            f"/v1/sessions/{session['id']}/messages",
            headers={"Authorization": "Bearer test-api-key"},
        )

    assert response.status_code == 202
    assert session_response.json()["status"] == "running"
    assert session_response.json()["last_message_status"] == "queued"
    assert len(messages_response.json()["messages"]) == 1
    assert messages_response.json()["messages"][0]["status"] == "queued"
    error_logs = [
        record
        for record in caplog.records
        if record.name == "dari.api.sessions"
        and record.message == "session.events_workflow_wakeup_failed"
    ]
    assert error_logs
    assert getattr(error_logs[-1], "session_id", None) == session["id"]
    assert getattr(error_logs[-1], "event_count", None) == 1


def test_send_session_events_returns_503_when_temporal_is_not_configured(
    monkeypatch,
) -> None:
    async def fake_create_temporal_client(settings, **kwargs):  # noqa: ANN001
        del settings, kwargs
        return DisabledTemporalClient()

    monkeypatch.setattr(
        "app.bootstrap.create_temporal_client",
        fake_create_temporal_client,
    )
    with build_test_client() as client:
        session = _create_session(client)

        response = _send_user_message_event(client, session_id=session["id"])
        session_response = client.get(
            f"/v1/sessions/{session['id']}",
            headers={"Authorization": "Bearer test-api-key"},
        )
        messages_response = client.get(
            f"/v1/sessions/{session['id']}/messages",
            headers={"Authorization": "Bearer test-api-key"},
        )

    assert response.status_code == 503
    assert response.json()["detail"] == "Temporal session execution is not configured."
    assert session_response.json()["status"] == "idle"
    assert session_response.json()["last_message_id"] is None
    assert session_response.json()["last_message_status"] is None
    assert messages_response.json()["messages"] == []


def test_get_message_returns_the_completed_message_record() -> None:
    with build_test_client() as client:
        session = _create_session(client)
        event_response = _send_user_message_event(
            client,
            session_id=session["id"],
            content=[{"type": "text", "text": "stream me"}],
        )
        message_id = event_response.json()["events"][0]["message_id"]

        response = client.get(
            f"/v1/sessions/{session['id']}/messages/{message_id}",
            headers={"Authorization": "Bearer test-api-key"},
        )
        session_response = client.get(
            f"/v1/sessions/{session['id']}",
            headers={"Authorization": "Bearer test-api-key"},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "completed"
    assert payload["output"]["parts"][0]["text"] == "Pi response: stream me"
    assert session_response.json()["status"] == "idle"
    assert session_response.json()["last_message_status"] == "completed"


def test_get_message_returns_404_for_unknown_or_mismatched_message() -> None:
    with build_test_client() as client:
        first_session = _create_session(client)
        second_session = _create_session(client)
        event_response = _send_user_message_event(
            client, session_id=first_session["id"]
        )
        message_id = event_response.json()["events"][0]["message_id"]

        missing = client.get(
            f"/v1/sessions/{first_session['id']}/messages/msg_missing",
            headers={"Authorization": "Bearer test-api-key"},
        )
        mismatched = client.get(
            f"/v1/sessions/{second_session['id']}/messages/{message_id}",
            headers={"Authorization": "Bearer test-api-key"},
        )

    assert missing.status_code == 404
    assert missing.json()["detail"] == (
        f"Unknown message 'msg_missing' for session '{first_session['id']}'."
    )
    assert mismatched.status_code == 404
    assert mismatched.json()["detail"] == (
        f"Unknown message '{message_id}' for session '{second_session['id']}'."
    )


def test_list_session_events_returns_full_history() -> None:
    with build_test_client() as client:
        session = _create_session(client)
        event_response = _send_user_message_event(
            client,
            session_id=session["id"],
            content=[{"type": "text", "text": "stream me"}],
        )
        message_id = event_response.json()["events"][0]["message_id"]

        response = client.get(
            f"/v1/sessions/{session['id']}/events",
            headers={"Authorization": "Bearer test-api-key"},
        )

    assert response.status_code == 200
    payload = response.json()
    assert [event["type"] for event in payload["events"]] == [
        "user.message",
        "session.status_running",
        "message.status",
        "message.status",
        "message.log.delta",
        "message.output.delta",
        "message.completed",
        "session.status_idle",
    ]
    assert payload["events"][0]["message_id"] == message_id
    assert payload["events"][0]["data"]["message_id"] == message_id


def test_stream_session_events_replays_completed_history() -> None:
    with build_test_client() as client:
        session = _create_session(client)
        event_response = _send_user_message_event(
            client,
            session_id=session["id"],
            content=[{"type": "text", "text": "stream me"}],
        )
        message_id = event_response.json()["events"][0]["message_id"]

        response = client.get(
            f"/v1/sessions/{session['id']}/stream",
            headers={
                "Authorization": "Bearer test-api-key",
                "Accept": "text/event-stream",
            },
        )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = _parse_sse_events(response.text)
    assert [event_id for event_id, _, _ in events] == [
        "evt_1",
        "evt_2",
        "evt_3",
        "evt_4",
        "evt_5",
        "evt_6",
        "evt_7",
        "evt_8",
    ]
    assert [event_type for _, event_type, _ in events] == [
        "user.message",
        "session.status_running",
        "message.status",
        "message.status",
        "message.log.delta",
        "message.output.delta",
        "message.completed",
        "session.status_idle",
    ]
    assert events[0][2]["message_id"] == message_id
    assert events[0][2]["data"]["content"] == [{"type": "text", "text": "stream me"}]
    assert events[1][2]["data"] == {"status": "running"}
    assert events[-1][2]["data"] == {"status": "idle"}


def test_stream_session_events_resumes_after_last_event_id() -> None:
    with build_test_client() as client:
        session = _create_session(client)
        _send_user_message_event(
            client,
            session_id=session["id"],
            content=[{"type": "text", "text": "resume me"}],
        )

        response = client.get(
            f"/v1/sessions/{session['id']}/stream",
            headers={
                "Authorization": "Bearer test-api-key",
                "Accept": "text/event-stream",
                "Last-Event-ID": "evt_4",
            },
        )

    events = _parse_sse_events(response.text)
    assert [event_id for event_id, _, _ in events] == [
        "evt_5",
        "evt_6",
        "evt_7",
        "evt_8",
    ]
    assert [event_type for _, event_type, _ in events] == [
        "message.log.delta",
        "message.output.delta",
        "message.completed",
        "session.status_idle",
    ]


def test_stream_message_events_replays_completed_history() -> None:
    with build_test_client() as client:
        session = _create_session(client)
        event_response = _send_user_message_event(
            client,
            session_id=session["id"],
            content=[{"type": "text", "text": "stream me"}],
        )
        message_id = event_response.json()["events"][0]["message_id"]

        response = client.get(
            f"/v1/sessions/{session['id']}/messages/{message_id}/events",
            headers={
                "Authorization": "Bearer test-api-key",
                "Accept": "text/event-stream",
            },
        )

    assert response.status_code == 200
    events = _parse_sse_events(response.text)
    assert [event_id for event_id, _, _ in events] == [
        "evt_3",
        "evt_4",
        "evt_5",
        "evt_6",
        "evt_7",
    ]
    assert [event_type for _, event_type, _ in events] == [
        "message.status",
        "message.status",
        "message.log.delta",
        "message.output.delta",
        "message.completed",
    ]
    assert events[0][2] == {"id": message_id, "status": "queued", "attempt": 1}
    assert events[1][2] == {"id": message_id, "status": "running", "attempt": 1}
    assert events[2][2] == {
        "stream": "stdout",
        "chunk": "Pi test runtime processed the text input.\n",
    }
    assert events[3][2] == {
        "type": "text_delta",
        "text": "Pi response: stream me",
    }
    assert events[4][2]["status"] == "completed"


def test_stream_message_events_resumes_after_last_event_id() -> None:
    with build_test_client() as client:
        session = _create_session(client)
        event_response = _send_user_message_event(
            client,
            session_id=session["id"],
            content=[{"type": "text", "text": "resume me"}],
        )
        message_id = event_response.json()["events"][0]["message_id"]

        response = client.get(
            f"/v1/sessions/{session['id']}/messages/{message_id}/events",
            headers={
                "Authorization": "Bearer test-api-key",
                "Accept": "text/event-stream",
                "Last-Event-ID": "evt_4",
            },
        )

    events = _parse_sse_events(response.text)
    assert [event_id for event_id, _, _ in events] == ["evt_5", "evt_6", "evt_7"]
    assert [event_type for _, event_type, _ in events] == [
        "message.log.delta",
        "message.output.delta",
        "message.completed",
    ]


def test_stream_message_events_returns_empty_after_terminal_event_cursor() -> None:
    with build_test_client() as client:
        session = _create_session(client)
        event_response = _send_user_message_event(
            client,
            session_id=session["id"],
            content=[{"type": "text", "text": "done"}],
        )
        message_id = event_response.json()["events"][0]["message_id"]

        response = client.get(
            f"/v1/sessions/{session['id']}/messages/{message_id}/events",
            headers={
                "Authorization": "Bearer test-api-key",
                "Accept": "text/event-stream",
                "Last-Event-ID": "evt_7",
            },
        )

    assert response.status_code == 200
    assert response.text == ""
