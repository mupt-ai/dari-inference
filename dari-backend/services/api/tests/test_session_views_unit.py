from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

from fastapi import HTTPException
import pytest

from agent_host.application import (
    AgentDeletedError,
    AgentNotFoundError,
    FileAccessError,
    FileNotFoundError,
    MessageNotFoundError,
    OrganizationCreditExhaustedError,
    OrganizationNotFoundError,
    OrganizationOutstandingMessageLimitExceededError,
    SessionAccessError,
    SessionNotFoundError,
    ToolResultConflictError,
    WorkspaceArchivePathError,
    WorkspaceArchiveUnavailableError,
)
from agent_host.contracts import SessionEventRecord, SessionResponseBody
from agent_host.contracts.session_events_api import (
    ToolResultSubmittedEventPayload,
    UserMessageEventPayload,
)
from agent_host.domain import MessageStatus, SessionStatus
from app.routes.v1.sessions import views as session_views


NOW = datetime(2026, 5, 17, tzinfo=UTC)


def _session_body() -> SessionResponseBody:
    return SessionResponseBody(
        id="sess_123",
        agent_id="agt_123",
        version_id="ver_123",
        internet_access=True,
        status=SessionStatus.IDLE,
        created_at=NOW,
    )


def _event(
    *,
    event_id: str = "evt_123",
    sequence_number: int = 1,
    event_type: str = "user.message",
    data: dict[str, Any] | None = None,
) -> SessionEventRecord:
    return SessionEventRecord(
        event_id=event_id,
        session_id="sess_123",
        message_id="msg_123",
        sequence_number=sequence_number,
        event_type=event_type,
        source="api",
        actor_type="user",
        actor_id="usr_123",
        data=data or {"content": [{"type": "text", "text": "hi"}]},
        created_at=NOW,
    )


class FakeMessageService:
    def __init__(
        self,
        *,
        error: Exception | None = None,
        tool_result: tuple[list[SessionEventRecord], bool] | None = None,
        snapshots: list[object] | None = None,
    ) -> None:
        self.error = error
        self.tool_result = tool_result
        self.snapshots = snapshots or []

    async def send_session_events(
        self, *args: Any, **kwargs: Any
    ) -> list[SessionEventRecord]:
        if self.error is not None:
            raise self.error
        return [_event()]

    async def submit_tool_result_event(
        self, *args: Any, **kwargs: Any
    ) -> tuple[list[SessionEventRecord], bool]:
        if self.error is not None:
            raise self.error
        return self.tool_result or ([_event(event_type="tool.result_submitted")], False)

    async def get_message(self, *args: Any, **kwargs: Any) -> object:
        return SimpleNamespace(id="msg_123", status=MessageStatus.COMPLETED)

    async def list_session_events(
        self, *args: Any, **kwargs: Any
    ) -> list[SessionEventRecord]:
        if self.error is not None:
            raise self.error
        return [_event()]

    async def get_session_event_snapshot(self, *args: Any, **kwargs: Any) -> object:
        if self.error is not None:
            raise self.error
        if self.snapshots:
            return self.snapshots.pop(0)
        return SimpleNamespace(events=[], status=SessionStatus.IDLE)


class FakeSessionService:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error

    async def get_session(self, *args: Any, **kwargs: Any) -> SessionResponseBody:
        if self.error is not None:
            raise self.error
        return _session_body()

    async def get_session_transcript(self, *args: Any, **kwargs: Any) -> object:
        if self.error is not None:
            raise self.error
        return SimpleNamespace(transcript=True)


class FakeWorkspaceArchiveService:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error

    async def create_workspace_archive(self, *args: Any, **kwargs: Any) -> object:
        if self.error is not None:
            raise self.error
        return SimpleNamespace(data=b"zip", filename="workspace.zip", size_bytes=3)


class AsyncSessionFactory:
    def __call__(self) -> "AsyncSessionFactory":
        return self

    async def __aenter__(self) -> object:
        return object()

    async def __aexit__(self, exc_type, exc, tb) -> None:  # noqa: ANN001
        return None


class FakeRequest:
    def __init__(self, *, last_event_id: str | None = None) -> None:
        self.headers = {}
        if last_event_id is not None:
            self.headers["Last-Event-ID"] = last_event_id
        self.disconnected = False

    async def is_disconnected(self) -> bool:
        return self.disconnected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "status_code"),
    [
        (session_views.TemporalNotConfiguredError("temporal missing"), 503),
        (SessionNotFoundError("missing"), 404),
        (OrganizationNotFoundError("missing org"), 404),
        (SessionAccessError("denied"), 403),
        (AgentDeletedError("deleted"), 409),
        (OrganizationCreditExhaustedError("no credits"), 402),
        (
            OrganizationOutstandingMessageLimitExceededError(
                organization_id="org_123",
                limit=1,
                outstanding=2,
            ),
            429,
        ),
        (FileNotFoundError("missing file"), 404),
        (FileAccessError("denied file"), 403),
        (MessageNotFoundError("missing message"), 404),
        (ToolResultConflictError("conflict"), 409),
        (ValueError("bad payload"), 400),
    ],
)
async def test_append_session_event_translates_ingress_errors(
    error: Exception,
    status_code: int,
) -> None:
    with pytest.raises(HTTPException) as exc_info:
        await session_views.append_session_event_and_wake_workflow(
            session_id="sess_123",
            payload=UserMessageEventPayload(
                type="user.message",
                content=[{"type": "text", "text": "hi"}],
            ),
            principal_id="org_123",
            session=object(),
            message_service=FakeMessageService(error=error),
            session_service=FakeSessionService(),
            temporal_client=object(),
            settings=SimpleNamespace(temporal_task_queue="queue"),
        )

    assert exc_info.value.status_code == status_code
    if status_code == 429:
        assert exc_info.value.detail["limit"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("event_type", "signal_tool_result", "workflow_error", "status_code"),
    [
        (
            "user.message",
            False,
            session_views.TemporalNotConfiguredError("temporal missing"),
            503,
        ),
        ("tool.result_submitted", True, RuntimeError("signal failed"), 503),
        ("user.message", False, RuntimeError("wake failed"), None),
    ],
)
async def test_append_session_event_handles_workflow_wakeup_errors(
    monkeypatch: pytest.MonkeyPatch,
    event_type: str,
    signal_tool_result: bool,
    workflow_error: Exception,
    status_code: int | None,
) -> None:
    async def fake_start_or_signal_session_workflow(*args: Any, **kwargs: Any) -> None:
        if event_type == "user.message":
            raise workflow_error

    async def fake_signal_external_tool_result(*args: Any, **kwargs: Any) -> None:
        if event_type == "tool.result_submitted":
            raise workflow_error

    monkeypatch.setattr(
        session_views,
        "start_or_signal_session_workflow",
        fake_start_or_signal_session_workflow,
    )
    monkeypatch.setattr(
        session_views,
        "signal_external_tool_result",
        fake_signal_external_tool_result,
    )
    payload = (
        UserMessageEventPayload(
            type="user.message",
            content=[{"type": "text", "text": "hi"}],
        )
        if event_type == "user.message"
        else ToolResultSubmittedEventPayload(
            type="tool.result_submitted",
            message_id="msg_123",
            tool_call_id="tool_123",
            result={"ok": True},
        )
    )
    service = FakeMessageService(
        tool_result=([_event(event_type="tool.result_submitted")], signal_tool_result)
    )

    coro = session_views.append_session_event_and_wake_workflow(
        session_id="sess_123",
        payload=payload,
        principal_id="org_123",
        session=object(),
        message_service=service,
        session_service=FakeSessionService(),
        temporal_client=object(),
        settings=SimpleNamespace(temporal_task_queue="queue"),
    )
    if status_code is None:
        response = await coro
        assert response.session.id == "sess_123"
    else:
        with pytest.raises(HTTPException) as exc_info:
            await coro
        assert exc_info.value.status_code == status_code


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "status_code"),
    [
        (SessionNotFoundError("missing"), 404),
        (SessionAccessError("denied"), 403),
        (WorkspaceArchivePathError("bad path"), 400),
        (WorkspaceArchiveUnavailableError("unavailable"), 409),
    ],
)
async def test_download_session_workspace_archive_translates_errors(
    error: Exception,
    status_code: int,
) -> None:
    with pytest.raises(HTTPException) as exc_info:
        await session_views.download_session_workspace_archive(
            "sess_123",
            path=["/workspace"],
            principal_id="org_123",
            session=object(),
            workspace_archive_service=FakeWorkspaceArchiveService(error),
        )

    assert exc_info.value.status_code == status_code


@pytest.mark.asyncio
async def test_download_session_workspace_archive_success_headers() -> None:
    response = await session_views.download_session_workspace_archive(
        "sess_123",
        principal_id="org_123",
        session=object(),
        workspace_archive_service=FakeWorkspaceArchiveService(),
    )

    assert response.body == b"zip"
    assert response.headers["content-length"] == "3"
    assert (
        response.headers["content-disposition"]
        == 'attachment; filename="workspace.zip"'
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "status_code"),
    [
        (AgentNotFoundError("missing agent"), 404),
        (SessionNotFoundError("missing"), 404),
        (SessionAccessError("denied"), 403),
    ],
)
async def test_get_session_transcript_translates_errors(
    error: Exception,
    status_code: int,
) -> None:
    with pytest.raises(HTTPException) as exc_info:
        await session_views.get_session_transcript(
            "sess_123",
            principal_id="org_123",
            session=object(),
            session_service=FakeSessionService(error),
        )

    assert exc_info.value.status_code == status_code


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "status_code"),
    [
        (SessionNotFoundError("missing"), 404),
        (SessionAccessError("denied"), 403),
    ],
)
async def test_list_session_events_translates_errors(
    error: Exception,
    status_code: int,
) -> None:
    with pytest.raises(HTTPException) as exc_info:
        await session_views.list_session_events(
            "sess_123",
            principal_id="org_123",
            session=object(),
            message_service=FakeMessageService(error=error),
        )

    assert exc_info.value.status_code == status_code


async def _collect_stream_chunks(response: object) -> list[object]:
    chunks = []
    async for chunk in response.body_iterator:
        chunks.append(chunk)
    return chunks


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "status_code"),
    [
        (SessionNotFoundError("missing"), 404),
        (SessionAccessError("denied"), 403),
    ],
)
async def test_build_session_events_stream_response_translates_snapshot_errors(
    error: Exception,
    status_code: int,
) -> None:
    with pytest.raises(HTTPException) as exc_info:
        await session_views.build_session_events_stream_response(
            session_id="sess_123",
            request=FakeRequest(),
            principal_id="org_123",
            session_factory=AsyncSessionFactory(),
            message_service=FakeMessageService(error=error),
        )

    assert exc_info.value.status_code == status_code


@pytest.mark.asyncio
async def test_build_session_events_stream_response_breaks_on_disconnect() -> None:
    request = FakeRequest()
    request.disconnected = True
    response = await session_views.build_session_events_stream_response(
        session_id="sess_123",
        request=request,
        principal_id="org_123",
        session_factory=AsyncSessionFactory(),
        message_service=FakeMessageService(),
    )

    assert await _collect_stream_chunks(response) == []


@pytest.mark.asyncio
async def test_build_session_events_stream_response_emits_until_terminal_event() -> (
    None
):
    terminal_event = _event(
        event_id="evt_terminal",
        event_type="session.status_changed",
        data={"to": SessionStatus.TERMINATED.value},
    )
    response = await session_views.build_session_events_stream_response(
        session_id="sess_123",
        request=FakeRequest(last_event_id="2"),
        principal_id="org_123",
        session_factory=AsyncSessionFactory(),
        message_service=FakeMessageService(
            snapshots=[
                SimpleNamespace(events=[], status=SessionStatus.IDLE),
                SimpleNamespace(events=[terminal_event], status=SessionStatus.RUNNING),
            ]
        ),
    )

    chunks = await _collect_stream_chunks(response)

    assert len(chunks) == 1
    assert "evt_terminal" in chunks[0]


@pytest.mark.asyncio
async def test_build_session_events_stream_response_breaks_on_terminal_status() -> None:
    response = await session_views.build_session_events_stream_response(
        session_id="sess_123",
        request=FakeRequest(),
        principal_id="org_123",
        session_factory=AsyncSessionFactory(),
        message_service=FakeMessageService(
            snapshots=[
                SimpleNamespace(events=[], status=SessionStatus.IDLE),
                SimpleNamespace(events=[], status=SessionStatus.TERMINATED),
            ]
        ),
    )

    assert await _collect_stream_chunks(response) == []


@pytest.mark.asyncio
async def test_build_session_events_stream_response_breaks_on_replay_once() -> None:
    response = await session_views.build_session_events_stream_response(
        session_id="sess_123",
        request=FakeRequest(),
        principal_id="org_123",
        session_factory=AsyncSessionFactory(),
        message_service=FakeMessageService(),
        replay_once=True,
    )

    assert await _collect_stream_chunks(response) == []


@pytest.mark.asyncio
async def test_build_session_events_stream_response_breaks_after_idle_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(session_views, "STREAM_IDLE_TIMEOUT_SECONDS", 0)
    response = await session_views.build_session_events_stream_response(
        session_id="sess_123",
        request=FakeRequest(),
        principal_id="org_123",
        session_factory=AsyncSessionFactory(),
        message_service=FakeMessageService(),
    )

    assert await _collect_stream_chunks(response) == []
