from __future__ import annotations

from datetime import UTC, datetime, timedelta

from agent_host.application.sessions import _build_session_transcript
from agent_host.contracts import SessionEventResponseBody


def _event(
    *,
    sequence: int,
    type_: str,
    message_id: str | None,
    data: dict[str, object],
) -> SessionEventResponseBody:
    return SessionEventResponseBody(
        id=f"sess_x:{sequence}",
        session_id="sess_x",
        message_id=message_id,
        type=type_,
        data=data,
        created_at=datetime(2026, 4, 29, 12, 0, sequence, tzinfo=UTC)
        + timedelta(seconds=sequence),
    )


def test_pi_events_route_to_their_message_id_not_latest_turn() -> None:
    events = [
        _event(
            sequence=1,
            type_="user.message",
            message_id="msg_1",
            data={"content": [{"type": "text", "text": "first"}]},
        ),
        _event(
            sequence=2,
            type_="user.message",
            message_id="msg_2",
            data={"content": [{"type": "text", "text": "second"}]},
        ),
        _event(
            sequence=3,
            type_="pi.message_end",
            message_id="msg_1",
            data={
                "message": {
                    "role": "assistant",
                    "content": [{"type": "text", "text": "reply one"}],
                }
            },
        ),
        _event(
            sequence=4,
            type_="pi.message_end",
            message_id="msg_2",
            data={
                "message": {
                    "role": "assistant",
                    "content": [{"type": "text", "text": "reply two"}],
                }
            },
        ),
    ]

    transcript = _build_session_transcript(events)

    assert [turn.message_id for turn in transcript] == ["msg_1", "msg_2"]
    assert transcript[0].assistant_content == [{"type": "text", "text": "reply one"}]
    assert transcript[1].assistant_content == [{"type": "text", "text": "reply two"}]
    assert transcript[0].assistant_status == "completed"
    assert transcript[1].assistant_status == "completed"


def test_orphan_pi_event_synthesizes_a_turn() -> None:
    events = [
        _event(
            sequence=1,
            type_="pi.message_end",
            message_id="msg_orphan",
            data={
                "message": {
                    "role": "assistant",
                    "content": [{"type": "text", "text": "lonely"}],
                }
            },
        ),
    ]

    transcript = _build_session_transcript(events)

    assert len(transcript) == 1
    assert transcript[0].message_id == "msg_orphan"
    assert transcript[0].assistant_content == [{"type": "text", "text": "lonely"}]


def test_agent_end_populates_completed_assistant_turn() -> None:
    events = [
        _event(
            sequence=1,
            type_="user.message",
            message_id="msg_1",
            data={"content": [{"type": "text", "text": "run tool"}]},
        ),
        _event(
            sequence=2,
            type_="message.status",
            message_id="msg_1",
            data={"status": "running"},
        ),
        _event(
            sequence=3,
            type_="pi.agent_end",
            message_id="msg_1",
            data={
                "messages": [
                    {
                        "role": "assistant",
                        "content": [
                            {
                                "type": "text",
                                "text": "retry_tool final result: attempts=3",
                            }
                        ],
                    }
                ]
            },
        ),
        _event(
            sequence=4,
            type_="message.completed",
            message_id="msg_1",
            data={"status": "completed"},
        ),
    ]

    transcript = _build_session_transcript(events)

    assert len(transcript) == 1
    assert transcript[0].assistant_status == "completed"
    assert transcript[0].assistant_content == [
        {"type": "text", "text": "retry_tool final result: attempts=3"}
    ]
    assert transcript[0].assistant_created_at == events[3].created_at


def test_agent_end_does_not_duplicate_incremental_pi_messages() -> None:
    events = [
        _event(
            sequence=1,
            type_="user.message",
            message_id="msg_1",
            data={"content": [{"type": "text", "text": "run tool"}]},
        ),
        _event(
            sequence=2,
            type_="pi.message_end",
            message_id="msg_1",
            data={
                "message": {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "toolCall",
                            "id": "call_1",
                            "name": "retry_tool",
                            "arguments": {"value": "x"},
                        }
                    ],
                }
            },
        ),
        _event(
            sequence=3,
            type_="pi.tool_execution_end",
            message_id="msg_1",
            data={
                "toolCallId": "call_1",
                "toolName": "retry_tool",
                "result": {"content": [{"type": "text", "text": "ok"}]},
                "isError": False,
            },
        ),
        _event(
            sequence=4,
            type_="pi.message_end",
            message_id="msg_1",
            data={
                "message": {
                    "role": "assistant",
                    "content": [{"type": "text", "text": "done"}],
                }
            },
        ),
        _event(
            sequence=5,
            type_="pi.agent_end",
            message_id="msg_1",
            data={
                "messages": [
                    {
                        "role": "assistant",
                        "content": [
                            {
                                "type": "toolCall",
                                "id": "call_1",
                                "name": "retry_tool",
                                "arguments": {"value": "x"},
                            }
                        ],
                    },
                    {
                        "role": "toolResult",
                        "toolCallId": "call_1",
                        "toolName": "retry_tool",
                        "content": [{"type": "text", "text": "ok"}],
                    },
                    {
                        "role": "assistant",
                        "content": [{"type": "text", "text": "done"}],
                    },
                ]
            },
        ),
    ]

    transcript = _build_session_transcript(events)

    assert transcript[0].assistant_status == "completed"
    assert transcript[0].assistant_content == [
        {
            "type": "toolCall",
            "id": "call_1",
            "name": "retry_tool",
            "arguments": {"value": "x"},
            "result": [{"type": "text", "text": "ok"}],
            "result_details": None,
            "is_error": False,
            "status": "completed",
        },
        {"type": "text", "text": "done"},
    ]


def test_agent_end_does_not_override_failed_incremental_message() -> None:
    events = [
        _event(
            sequence=1,
            type_="user.message",
            message_id="msg_1",
            data={"content": [{"type": "text", "text": "run tool"}]},
        ),
        _event(
            sequence=2,
            type_="pi.message_end",
            message_id="msg_1",
            data={
                "message": {
                    "role": "assistant",
                    "content": [],
                    "errorMessage": "tool failed",
                }
            },
        ),
        _event(
            sequence=3,
            type_="pi.agent_end",
            message_id="msg_1",
            data={
                "messages": [
                    {
                        "role": "assistant",
                        "content": [{"type": "text", "text": "should not complete"}],
                    }
                ]
            },
        ),
    ]

    transcript = _build_session_transcript(events)

    assert transcript[0].assistant_status == "failed"
    assert transcript[0].error_message == "tool failed"
    assert transcript[0].assistant_created_at == events[1].created_at


def test_message_failed_routes_by_message_id() -> None:
    events = [
        _event(
            sequence=1,
            type_="user.message",
            message_id="msg_1",
            data={"content": [{"type": "text", "text": "first"}]},
        ),
        _event(
            sequence=2,
            type_="user.message",
            message_id="msg_2",
            data={"content": [{"type": "text", "text": "second"}]},
        ),
        _event(
            sequence=3,
            type_="message.failed",
            message_id="msg_1",
            data={"error": {"message": "boom"}},
        ),
    ]

    transcript = _build_session_transcript(events)

    assert transcript[0].assistant_status == "failed"
    assert transcript[0].error_message == "boom"
    assert transcript[1].assistant_status == "queued"
    assert transcript[1].error_message is None
