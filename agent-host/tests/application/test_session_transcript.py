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
