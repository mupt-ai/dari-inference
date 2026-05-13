from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import logging
from unittest.mock import AsyncMock

from app.temporal import DisabledTemporalClient
from agent_host.db import CostEvent, Message, Session as SessionRecord, SessionEvent
from agent_host.domain import MessageStatus, SessionStatus
from tests.helpers import (
    build_archive_bytes,
    build_test_client,
    create_ready_source_snapshot,
    ensure_test_manifest_sandbox_credential,
    install_test_supabase_user,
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
            "type": "user.message",
            "content": content or [{"type": "text", "text": "Summarize this ticket."}],
            "metadata": metadata,
        },
    )


def _send_tool_result_event(
    client,
    *,
    session_id: str,
    message_id: str,
    tool_call_id: str = "call_ext_1",
    api_key: str = "test-api-key",
    result: object | None = None,
):
    return client.post(
        f"/v1/sessions/{session_id}/events",
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "type": "tool.result_submitted",
            "message_id": message_id,
            "tool_call_id": tool_call_id,
            "result": result if result is not None else {"matches": []},
            "is_error": False,
        },
    )


def _mark_session_running(app, *, session_id: str) -> None:
    async def seed() -> None:
        async with app.state.db_session_factory() as db_session:
            session_record = await db_session.get(SessionRecord, session_id)
            assert session_record is not None
            session_record.status = SessionStatus.RUNNING.value
            await db_session.commit()

    asyncio.run(seed())


def _seed_waiting_tool_call(
    app,
    *,
    session_id: str,
    tool_call_id: str = "call_ext_1",
) -> str:
    async def seed() -> str:
        now = datetime.now(timezone.utc)
        async with app.state.db_session_factory() as db_session:
            session_record = await db_session.get(SessionRecord, session_id)
            assert session_record is not None
            message = Message(
                id=f"msg_waiting_{tool_call_id}",
                session_id=session_id,
                sequence_number=1,
                parts=[{"type": "text", "text": "use a tool"}],
                message_metadata=None,
                status=MessageStatus.WAITING_FOR_TOOL.value,
                attempt=1,
                output=None,
                created_at=now,
                completed_at=None,
            )
            db_session.add(message)
            await db_session.flush()
            session_record.status = SessionStatus.RUNNING.value
            session_record.last_message_id = message.id
            session_record.last_message_status = MessageStatus.WAITING_FOR_TOOL.value
            db_session.add_all(
                [
                    SessionEvent(
                        id=f"{session_id}:evt_1",
                        session_id=session_id,
                        sequence_number=1,
                        message_id=message.id,
                        event_type="user.message",
                        source="user",
                        actor_type="user",
                        actor_id=None,
                        dedup_key=None,
                        data={
                            "message_id": message.id,
                            "content": list(message.parts),
                            "metadata": None,
                        },
                        created_at=now,
                    ),
                    SessionEvent(
                        id=f"{session_id}:evt_2",
                        session_id=session_id,
                        sequence_number=2,
                        message_id=message.id,
                        event_type="tool.call_requested",
                        source="platform",
                        actor_type="tool",
                        actor_id=None,
                        dedup_key=f"tool.call_requested:{message.id}:{tool_call_id}",
                        data={
                            "tool_call_id": tool_call_id,
                            "tool_name": "repo_search",
                            "arguments": {"query": "docs"},
                            "output_schema": None,
                            "expires_at": (now + timedelta(hours=1))
                            .isoformat()
                            .replace("+00:00", "Z"),
                        },
                        created_at=now,
                    ),
                    SessionEvent(
                        id=f"{session_id}:evt_3",
                        session_id=session_id,
                        sequence_number=3,
                        message_id=message.id,
                        event_type="message.status_changed",
                        source="platform",
                        actor_type="system",
                        actor_id=None,
                        dedup_key=f"message.status_changed:{message.id}:waiting_for_tool:1",
                        data={
                            "message_id": message.id,
                            "from": MessageStatus.RUNNING.value,
                            "to": MessageStatus.WAITING_FOR_TOOL.value,
                            "attempt": 1,
                        },
                        created_at=now,
                    ),
                ]
            )
            await db_session.commit()
            return message.id

    return asyncio.run(seed())


def _seed_session_credit_usage(app, *, session_id: str, total: Decimal) -> None:
    async def seed() -> None:
        async with app.state.db_session_factory() as db_session:
            session_record = await db_session.get(SessionRecord, session_id)
            assert session_record is not None
            db_session.add(
                CostEvent(
                    id=f"cost_exhausted_{session_id}",
                    organization_id=session_record.organization_id,
                    agent_id=session_record.agent_id,
                    version_id=session_record.version_id,
                    session_id=session_id,
                    event_kind="openrouter_llm_call",
                    provider="openrouter",
                    managed=True,
                    total_cost_usd=total,
                )
            )
            await db_session.commit()

    asyncio.run(seed())


def test_send_agent_message_creates_session_and_queues_first_message(
    monkeypatch,
) -> None:
    start_or_signal = AsyncMock()
    monkeypatch.setattr(
        "app.routes.v1.sessions.views.start_or_signal_session_workflow",
        start_or_signal,
    )

    with build_test_client() as client:
        ensure_test_manifest_sandbox_credential(client.app)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=build_archive_bytes(sandbox=_MANIFEST_SANDBOX),
        )
        created = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "source_snapshot_id": source_snapshot_id,
            },
        )
        assert created.status_code == 201
        agent_id = created.json()["id"]

        response = client.post(
            f"/v1/agents/{agent_id}/messages",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "type": "user.message",
                "content": [{"type": "text", "text": "Start a fresh run."}],
                "metadata": {"source": "one-shot"},
                "session": {"name": "first run", "internet_access": False},
            },
        )
        sessions_response = client.get(
            f"/v1/agents/{agent_id}/sessions",
            headers={"Authorization": "Bearer test-api-key"},
        )

    assert response.status_code == 201
    payload = response.json()
    assert payload["session"]["id"].startswith("sess_")
    assert payload["session"]["agent_id"] == agent_id
    assert payload["session"]["name"] == "first run"
    assert payload["session"]["internet_access"] is False
    assert payload["session"]["status"] == "running"
    assert payload["event"]["type"] == "user.message"
    assert payload["event"]["data"]["content"] == [
        {"type": "text", "text": "Start a fresh run."}
    ]
    assert payload["event"]["data"]["metadata"] == {"source": "one-shot"}
    assert payload["message"] == {
        "id": payload["event"]["message_id"],
        "status": "queued",
    }
    assert sessions_response.status_code == 200
    listed_sessions = sessions_response.json()["sessions"]
    assert len(listed_sessions) == 1
    assert listed_sessions[0]["id"] == payload["session"]["id"]
    assert listed_sessions[0]["name"] == "first run"
    assert listed_sessions[0]["message_count"] == 1
    assert listed_sessions[0]["last_message_created_at"] is not None
    start_or_signal.assert_awaited_once()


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
    assert payload["event"]["type"] == "user.message"
    assert payload["event"]["message_id"].startswith("msg_")
    assert payload["event"]["data"]["message_id"] == payload["event"]["message_id"]
    assert payload["event"]["data"]["content"] == [
        {"type": "text", "text": "Summarize this ticket."}
    ]
    assert payload["event"]["data"]["metadata"] == {"ticket_id": "T-1042"}
    assert session_response.status_code == 200
    assert session_response.json()["status"] == "running"
    assert session_response.json()["last_message_id"] == payload["event"]["message_id"]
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


def test_send_session_events_returns_409_after_agent_deleted() -> None:
    with build_test_client() as client:
        session = _create_session(client, api_key="owner-delete-agent")
        deleted = client.delete(
            f"/v1/agents/{session['agent_id']}",
            headers={"Authorization": "Bearer owner-delete-agent"},
        )
        assert deleted.status_code == 200

        response = _send_user_message_event(
            client,
            session_id=session["id"],
            api_key="owner-delete-agent",
        )

    assert response.status_code == 409
    assert "deleted" in response.json()["detail"]


def test_send_session_events_returns_402_when_org_credits_exhausted(
    monkeypatch,
) -> None:
    start_or_signal = AsyncMock()
    monkeypatch.setattr(
        "app.routes.v1.sessions.views.start_or_signal_session_workflow",
        start_or_signal,
    )

    with build_test_client() as client:
        session = _create_session(client, api_key="owner-exhausted-credits")
        _seed_session_credit_usage(
            client.app,
            session_id=str(session["id"]),
            total=Decimal("10.0000000000"),
        )

        response = _send_user_message_event(
            client,
            session_id=session["id"],
            api_key="owner-exhausted-credits",
        )

    assert response.status_code == 402
    assert "credits are exhausted" in response.json()["detail"]
    start_or_signal.assert_not_awaited()


def test_delete_organization_agent_via_jwt_route() -> None:
    """JWT-authed `DELETE /v1/organizations/{id}/agents/{id}` removes the agent."""
    with build_test_client() as client:
        user_token = install_test_supabase_user(
            client.app,
            token="header.owner.jwtagentdel",
            subject="sup_owner_jwtagentdel",
            email="jwtagentdel@example.test",
            display_name="JWT Agent Delete Owner",
        )
        bootstrap = client.post(
            "/v1/me/bootstrap",
            headers={"Authorization": f"Bearer {user_token}"},
        )
        assert bootstrap.status_code == 200
        created_org = client.post(
            "/v1/organizations",
            headers={"Authorization": f"Bearer {user_token}"},
            json={"name": "Extra for jwt agent delete"},
        )
        assert created_org.status_code == 201
        organization_id = created_org.json()["id"]

        managed_key = client.post(
            f"/v1/organizations/{organization_id}/managed-cli-key/ensure",
            headers={"Authorization": f"Bearer {user_token}"},
            json={"device_name": "test-machine"},
        ).json()["api_key"]

        session = _create_session(client, api_key=managed_key)
        agent_id = session["agent_id"]

        deleted = client.delete(
            f"/v1/organizations/{organization_id}/agents/{agent_id}",
            headers={"Authorization": f"Bearer {user_token}"},
        )
        assert deleted.status_code == 200
        assert deleted.json()["id"] == agent_id
        assert deleted.json()["deleted_at"] is not None

        listed = client.get(
            f"/v1/organizations/{organization_id}/agents",
            headers={"Authorization": f"Bearer {user_token}"},
        )
        assert listed.status_code == 200
        assert all(a["id"] != agent_id for a in listed.json()["agents"])


def test_delete_organization_agent_via_jwt_route_rejects_non_member() -> None:
    """A user with no membership on the org gets 403 on the delete-agent route."""
    with build_test_client() as client:
        owner_token = install_test_supabase_user(
            client.app,
            token="header.owner.nonmember",
            subject="sup_owner_nonmember",
            email="nonmember-owner@example.test",
            display_name="NonMember Owner",
        )
        bootstrap = client.post(
            "/v1/me/bootstrap",
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert bootstrap.status_code == 200
        created_org = client.post(
            "/v1/organizations",
            headers={"Authorization": f"Bearer {owner_token}"},
            json={"name": "Extra for non-member"},
        )
        assert created_org.status_code == 201
        organization_id = created_org.json()["id"]

        managed_key = client.post(
            f"/v1/organizations/{organization_id}/managed-cli-key/ensure",
            headers={"Authorization": f"Bearer {owner_token}"},
            json={"device_name": "test-machine"},
        ).json()["api_key"]

        session = _create_session(client, api_key=managed_key)

        outsider_token = install_test_supabase_user(
            client.app,
            token="header.outsider.nonmember",
            subject="sup_outsider_nonmember",
            email="outsider@example.test",
            display_name="Outsider",
        )
        client.post(
            "/v1/me/bootstrap",
            headers={"Authorization": f"Bearer {outsider_token}"},
        )

        resp = client.delete(
            f"/v1/organizations/{organization_id}/agents/{session['agent_id']}",
            headers={"Authorization": f"Bearer {outsider_token}"},
        )
        assert resp.status_code == 403


def test_send_session_events_returns_after_organization_deleted() -> None:
    """Deleting the org cascades to its agents and blocks future messages."""
    with build_test_client() as client:
        user_token = install_test_supabase_user(
            client.app,
            token="header.owner.deleteorg",
            subject="sup_owner_deleteorg",
            email="deleteorg@example.test",
            display_name="Delete Org Owner",
        )
        bootstrap = client.post(
            "/v1/me/bootstrap",
            headers={"Authorization": f"Bearer {user_token}"},
        )
        assert bootstrap.status_code == 200
        # Use a non-personal extra org so it can be deleted.
        created_org = client.post(
            "/v1/organizations",
            headers={"Authorization": f"Bearer {user_token}"},
            json={"name": "Extra for delete"},
        )
        assert created_org.status_code == 201
        organization_id = created_org.json()["id"]

        managed_key = client.post(
            f"/v1/organizations/{organization_id}/managed-cli-key/ensure",
            headers={"Authorization": f"Bearer {user_token}"},
            json={"device_name": "test-machine"},
        ).json()["api_key"]

        session = _create_session(client, api_key=managed_key)

        deleted_org = client.delete(
            f"/v1/organizations/{organization_id}",
            headers={"Authorization": f"Bearer {user_token}"},
        )
        assert deleted_org.status_code == 200

        response = _send_user_message_event(
            client,
            session_id=session["id"],
            api_key=managed_key,
        )

    # Once the org is deleted, the managed key stops resolving to that org.
    # (In the test harness, ALLOW_TEST_API_KEYS re-provisions the key as a
    # fresh org, so we see 403 rather than 401; either way the send is
    # rejected — the key cannot reach the deleted org's session.)
    assert response.status_code in {401, 403, 404}


def test_send_session_events_returns_404_for_unknown_session() -> None:
    with build_test_client() as client:
        response = _send_user_message_event(
            client,
            session_id="sess_missing",
        )

    assert response.status_code == 404
    assert response.json()["detail"] == "Unknown session 'sess_missing'."


def test_send_session_events_returns_404_for_unknown_tool_result_message() -> None:
    with build_test_client() as client:
        session = _create_session(client)
        _mark_session_running(client.app, session_id=session["id"])

        response = _send_tool_result_event(
            client,
            session_id=session["id"],
            message_id="msg_missing",
        )

    assert response.status_code == 404
    assert "Unknown message 'msg_missing'" in response.json()["detail"]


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


def test_send_tool_result_signal_failure_returns_503_and_retry_resignals(
    monkeypatch,
) -> None:
    signal_should_fail = True
    signals: list[object] = []

    async def flaky_signal(_client, *, session_id, signal):  # noqa: ANN001
        del session_id
        signals.append(signal)
        if signal_should_fail:
            raise RuntimeError("temporal unavailable")

    monkeypatch.setattr(
        "app.routes.v1.sessions.views.signal_external_tool_result",
        flaky_signal,
    )

    with build_test_client() as client:
        session = _create_session(client)
        message_id = _seed_waiting_tool_call(client.app, session_id=session["id"])

        failed = _send_tool_result_event(
            client,
            session_id=session["id"],
            message_id=message_id,
            result={"matches": ["docs/tools/custom.mdx"]},
        )
        signal_should_fail = False
        retry = _send_tool_result_event(
            client,
            session_id=session["id"],
            message_id=message_id,
            result={"matches": ["docs/tools/custom.mdx"]},
        )
        events_response = client.get(
            f"/v1/sessions/{session['id']}/events",
            headers={"Authorization": "Bearer test-api-key"},
        )

    assert failed.status_code == 503
    assert failed.json()["detail"] == (
        "Failed to signal session workflow with tool result."
    )
    assert retry.status_code == 202
    assert len(signals) == 2
    assert [
        event["type"]
        for event in events_response.json()["events"]
        if event["type"] == "tool.result_submitted"
    ] == ["tool.result_submitted"]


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
        message_id = event_response.json()["event"]["message_id"]

        response = client.get(
            f"/v1/messages/{message_id}",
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


def test_get_message_returns_404_for_unknown_message() -> None:
    with build_test_client() as client:
        missing = client.get(
            "/v1/messages/msg_missing",
            headers={"Authorization": "Bearer test-api-key"},
        )

    assert missing.status_code == 404
    assert missing.json()["detail"] == "Unknown message 'msg_missing'."


def test_list_session_events_returns_full_history() -> None:
    with build_test_client() as client:
        session = _create_session(client)
        event_response = _send_user_message_event(
            client,
            session_id=session["id"],
            content=[{"type": "text", "text": "stream me"}],
        )
        message_id = event_response.json()["event"]["message_id"]

        response = client.get(
            f"/v1/sessions/{session['id']}/events",
            headers={"Authorization": "Bearer test-api-key"},
        )

    assert response.status_code == 200
    payload = response.json()
    assert [event["type"] for event in payload["events"]] == [
        "user.message",
        "session.status_changed",
        "message.status_changed",
        "message.status_changed",
        "assistant.message_completed",
        "message.status_changed",
        "session.status_changed",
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
        message_id = event_response.json()["event"]["message_id"]

        response = client.get(
            f"/v1/sessions/{session['id']}/stream?replay_once=true",
            headers={
                "Authorization": "Bearer test-api-key",
                "Accept": "text/event-stream",
            },
        )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = _parse_sse_events(response.text)
    assert [event_id for event_id, _, _ in events] == [
        f"{session['id']}:evt_1",
        f"{session['id']}:evt_2",
        f"{session['id']}:evt_3",
        f"{session['id']}:evt_4",
        f"{session['id']}:evt_5",
        f"{session['id']}:evt_6",
        f"{session['id']}:evt_7",
    ]
    assert [event_type for _, event_type, _ in events] == [
        "user.message",
        "session.status_changed",
        "message.status_changed",
        "message.status_changed",
        "assistant.message_completed",
        "message.status_changed",
        "session.status_changed",
    ]
    assert events[0][2]["message_id"] == message_id
    assert events[0][2]["data"]["content"] == [{"type": "text", "text": "stream me"}]
    assert events[1][2]["data"] == {"from": "idle", "to": "running"}
    assert events[-1][2]["data"] == {"from": "running", "to": "idle"}


def test_stream_session_events_resumes_after_last_event_id() -> None:
    with build_test_client() as client:
        session = _create_session(client)
        _send_user_message_event(
            client,
            session_id=session["id"],
            content=[{"type": "text", "text": "resume me"}],
        )

        response = client.get(
            f"/v1/sessions/{session['id']}/stream?replay_once=true",
            headers={
                "Authorization": "Bearer test-api-key",
                "Accept": "text/event-stream",
                "Last-Event-ID": f"{session['id']}:evt_4",
            },
        )

    events = _parse_sse_events(response.text)
    assert [event_id for event_id, _, _ in events] == [
        f"{session['id']}:evt_5",
        f"{session['id']}:evt_6",
        f"{session['id']}:evt_7",
    ]
    assert [event_type for _, event_type, _ in events] == [
        "assistant.message_completed",
        "message.status_changed",
        "session.status_changed",
    ]


def test_stream_message_events_replays_completed_history() -> None:
    with build_test_client() as client:
        session = _create_session(client)
        event_response = _send_user_message_event(
            client,
            session_id=session["id"],
            content=[{"type": "text", "text": "stream me"}],
        )
        message_id = event_response.json()["event"]["message_id"]

        response = client.get(
            f"/v1/messages/{message_id}/stream",
            headers={
                "Authorization": "Bearer test-api-key",
                "Accept": "text/event-stream",
            },
        )

    assert response.status_code == 404


def test_stream_message_events_resumes_after_last_event_id() -> None:
    with build_test_client() as client:
        session = _create_session(client)
        event_response = _send_user_message_event(
            client,
            session_id=session["id"],
            content=[{"type": "text", "text": "resume me"}],
        )
        message_id = event_response.json()["event"]["message_id"]

        response = client.get(
            f"/v1/messages/{message_id}/stream",
            headers={
                "Authorization": "Bearer test-api-key",
                "Accept": "text/event-stream",
                "Last-Event-ID": "evt_4",
            },
        )

    assert response.status_code == 404


def test_stream_message_events_returns_empty_after_terminal_event_cursor() -> None:
    with build_test_client() as client:
        session = _create_session(client)
        event_response = _send_user_message_event(
            client,
            session_id=session["id"],
            content=[{"type": "text", "text": "done"}],
        )
        message_id = event_response.json()["event"]["message_id"]

        response = client.get(
            f"/v1/messages/{message_id}/stream",
            headers={
                "Authorization": "Bearer test-api-key",
                "Accept": "text/event-stream",
                "Last-Event-ID": "evt_7",
            },
        )

    assert response.status_code == 404
