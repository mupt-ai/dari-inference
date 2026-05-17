from __future__ import annotations

from datetime import UTC, datetime, timedelta

import agent_host.application.sessions as sessions_module
from agent_host.application.sessions import (
    _build_session_timeline,
    _manifest_internet_access,
    _resolve_session_llm_id,
)
from agent_host.db import SessionEvent


def _event(
    *,
    sequence: int,
    type_: str,
    message_id: str | None,
    data: dict[str, object],
    source: str = "platform",
    actor_type: str = "system",
) -> SessionEvent:
    return SessionEvent(
        id=f"sess_x:evt_{sequence}",
        session_id="sess_x",
        sequence_number=sequence,
        message_id=message_id,
        event_type=type_,
        source=source,
        actor_type=actor_type,
        actor_id=None,
        dedup_key=None,
        data=data,
        created_at=datetime(2026, 4, 29, 12, 0, 0, tzinfo=UTC)
        + timedelta(seconds=sequence),
    )


def test_timeline_routes_assistant_events_to_their_message_id() -> None:
    timeline = _build_session_timeline(
        [
            _event(
                sequence=1,
                type_="user.message",
                message_id="msg_1",
                data={"content": [{"type": "text", "text": "first"}]},
                source="user",
                actor_type="user",
            ),
            _event(
                sequence=2,
                type_="user.message",
                message_id="msg_2",
                data={"content": [{"type": "text", "text": "second"}]},
                source="user",
                actor_type="user",
            ),
            _event(
                sequence=3,
                type_="assistant.message_completed",
                message_id="msg_1",
                data={"content": [{"type": "text", "text": "reply one"}]},
                source="pi",
                actor_type="assistant",
            ),
            _event(
                sequence=4,
                type_="assistant.message_completed",
                message_id="msg_2",
                data={"content": [{"type": "text", "text": "reply two"}]},
                source="pi",
                actor_type="assistant",
            ),
        ]
    )

    assistant_items = [
        item for item in timeline.items if item.type == "assistant_message"
    ]
    assert [item.message_id for item in assistant_items] == ["msg_1", "msg_2"]
    assert assistant_items[0].content == [{"type": "text", "text": "reply one"}]
    assert assistant_items[1].content == [{"type": "text", "text": "reply two"}]


def test_timeline_merges_tool_lifecycle_events() -> None:
    timeline = _build_session_timeline(
        [
            _event(
                sequence=1,
                type_="tool.call_requested",
                message_id="msg_1",
                data={
                    "tool_call_id": "call_1",
                    "tool_name": "read",
                    "arguments": {"path": "README.md"},
                },
            ),
            _event(
                sequence=2,
                type_="tool.call_completed",
                message_id="msg_1",
                data={
                    "tool_call_id": "call_1",
                    "tool_name": "read",
                    "result": [{"type": "text", "text": "ok"}],
                    "is_error": False,
                },
                source="pi",
                actor_type="tool",
            ),
        ]
    )

    tool_items = [item for item in timeline.items if item.type == "tool_call"]
    assert len(tool_items) == 1
    assert tool_items[0].tool_call_id == "call_1"
    assert tool_items[0].status == "completed"
    assert tool_items[0].result == [{"type": "text", "text": "ok"}]


def test_timeline_filters_tool_result_blocks_from_assistant_content() -> None:
    timeline = _build_session_timeline(
        [
            _event(
                sequence=1,
                type_="assistant.message_completed",
                message_id="msg_1",
                data={
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_call_id": "call_1",
                            "content": [{"type": "text", "text": "tool output"}],
                        },
                        {"type": "text", "text": "final response"},
                    ]
                },
                source="pi",
                actor_type="assistant",
            ),
        ]
    )

    assistant_items = [
        item for item in timeline.items if item.type == "assistant_message"
    ]
    assert len(assistant_items) == 1
    assert assistant_items[0].content == [{"type": "text", "text": "final response"}]


def test_timeline_omits_tool_result_only_assistant_messages() -> None:
    timeline = _build_session_timeline(
        [
            _event(
                sequence=1,
                type_="assistant.message_completed",
                message_id="msg_1",
                data={
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_call_id": "call_1",
                            "content": [{"type": "text", "text": "tool output"}],
                        }
                    ]
                },
                source="pi",
                actor_type="assistant",
            ),
        ]
    )

    assert [item.type for item in timeline.items] == []


def test_timeline_omits_empty_thinking_blocks() -> None:
    timeline = _build_session_timeline(
        [
            _event(
                sequence=1,
                type_="assistant.message_completed",
                message_id="msg_1",
                data={
                    "content": [
                        {"type": "thinking", "thinking": "   "},
                        {"type": "text", "text": "final response"},
                    ]
                },
                source="pi",
                actor_type="assistant",
            ),
        ]
    )

    assistant_items = [
        item for item in timeline.items if item.type == "assistant_message"
    ]
    assert len(assistant_items) == 1
    assert assistant_items[0].content == [{"type": "text", "text": "final response"}]


def test_timeline_preserves_non_empty_thinking_blocks() -> None:
    timeline = _build_session_timeline(
        [
            _event(
                sequence=1,
                type_="assistant.message_completed",
                message_id="msg_1",
                data={
                    "content": [
                        {"type": "thinking", "thinking": "reasoning summary"},
                        {"type": "text", "text": "final response"},
                    ]
                },
                source="pi",
                actor_type="assistant",
            ),
        ]
    )

    assistant_items = [
        item for item in timeline.items if item.type == "assistant_message"
    ]
    assert len(assistant_items) == 1
    assert assistant_items[0].content == [
        {"type": "thinking", "thinking": "reasoning summary"},
        {"type": "text", "text": "final response"},
    ]


def test_timeline_places_tool_calls_before_final_assistant_response() -> None:
    timeline = _build_session_timeline(
        [
            _event(
                sequence=1,
                type_="user.message",
                message_id="msg_1",
                data={"content": [{"type": "text", "text": "hi"}]},
                source="user",
                actor_type="user",
            ),
            _event(
                sequence=2,
                type_="assistant.message_completed",
                message_id="msg_1",
                data={"content": [{"type": "text", "text": "I'll check."}]},
                source="pi",
                actor_type="assistant",
            ),
            _event(
                sequence=3,
                type_="tool.call_requested",
                message_id="msg_1",
                data={"tool_call_id": "call_1", "tool_name": "read"},
            ),
            _event(
                sequence=4,
                type_="tool.call_completed",
                message_id="msg_1",
                data={
                    "tool_call_id": "call_1",
                    "tool_name": "read",
                    "result": [{"type": "text", "text": "tool output"}],
                },
                source="pi",
                actor_type="tool",
            ),
            _event(
                sequence=5,
                type_="assistant.message_completed",
                message_id="msg_1",
                data={"content": [{"type": "text", "text": "done"}]},
                source="pi",
                actor_type="assistant",
            ),
        ]
    )

    assert [(item.type, item.message_id) for item in timeline.items] == [
        ("user_message", "msg_1"),
        ("tool_call", "msg_1"),
        ("assistant_message", "msg_1"),
    ]
    assistant = [item for item in timeline.items if item.type == "assistant_message"][0]
    assert assistant.content == [{"type": "text", "text": "done"}]


def test_pending_message_status_synthesizes_assistant_placeholder() -> None:
    timeline = _build_session_timeline(
        [
            _event(
                sequence=1,
                type_="user.message",
                message_id="msg_1",
                data={"content": [{"type": "text", "text": "hi"}]},
                source="user",
                actor_type="user",
            ),
            _event(
                sequence=2,
                type_="message.status_changed",
                message_id="msg_1",
                data={"from": "queued", "to": "running", "attempt": 1},
            ),
        ]
    )

    assert timeline.items[-1].type == "assistant_message"
    assert timeline.items[-1].message_id == "msg_1"
    assert timeline.items[-1].status == "running"


def test_multiple_pending_placeholders_follow_their_user_messages() -> None:
    timeline = _build_session_timeline(
        [
            _event(
                sequence=1,
                type_="user.message",
                message_id="msg_1",
                data={"content": [{"type": "text", "text": "first"}]},
                source="user",
                actor_type="user",
            ),
            _event(
                sequence=2,
                type_="user.message",
                message_id="msg_2",
                data={"content": [{"type": "text", "text": "second"}]},
                source="user",
                actor_type="user",
            ),
            _event(
                sequence=3,
                type_="message.status_changed",
                message_id="msg_1",
                data={"from": "queued", "to": "running", "attempt": 1},
            ),
            _event(
                sequence=4,
                type_="message.status_changed",
                message_id="msg_2",
                data={"from": "queued", "to": "running", "attempt": 1},
            ),
        ]
    )

    assert [(item.type, item.message_id) for item in timeline.items] == [
        ("user_message", "msg_1"),
        ("assistant_message", "msg_1"),
        ("user_message", "msg_2"),
        ("assistant_message", "msg_2"),
    ]


def test_latest_assistant_message_completed_replaces_earlier_content() -> None:
    timeline = _build_session_timeline(
        [
            _event(
                sequence=1,
                type_="user.message",
                message_id="msg_1",
                data={"content": [{"type": "text", "text": "hi"}]},
                source="user",
                actor_type="user",
            ),
            _event(
                sequence=2,
                type_="assistant.message_completed",
                message_id="msg_1",
                data={"content": [{"type": "text", "text": "partial"}]},
                source="pi",
                actor_type="assistant",
            ),
            _event(
                sequence=3,
                type_="assistant.message_completed",
                message_id="msg_1",
                data={"content": [{"type": "text", "text": "final"}]},
                source="pi",
                actor_type="assistant",
            ),
        ]
    )

    assistant_items = [
        item for item in timeline.items if item.type == "assistant_message"
    ]
    assert len(assistant_items) == 1
    assert assistant_items[0].content == [{"type": "text", "text": "final"}]


def test_empty_assistant_message_completed_does_not_replace_content() -> None:
    timeline = _build_session_timeline(
        [
            _event(
                sequence=1,
                type_="user.message",
                message_id="msg_1",
                data={"content": [{"type": "text", "text": "hi"}]},
                source="user",
                actor_type="user",
            ),
            _event(
                sequence=2,
                type_="assistant.message_completed",
                message_id="msg_1",
                data={"content": [{"type": "text", "text": "real final answer"}]},
                source="pi",
                actor_type="assistant",
            ),
            _event(
                sequence=3,
                type_="assistant.message_completed",
                message_id="msg_1",
                data={"content": []},
                source="platform",
                actor_type="assistant",
            ),
            _event(
                sequence=4,
                type_="message.status_changed",
                message_id="msg_1",
                data={"from": "running", "to": "completed", "attempt": 1},
            ),
        ]
    )

    assistant_items = [
        item for item in timeline.items if item.type == "assistant_message"
    ]
    assert len(assistant_items) == 1
    assert assistant_items[0].id == "sess_x:evt_2"
    assert assistant_items[0].status == "completed"
    assert assistant_items[0].content == [{"type": "text", "text": "real final answer"}]


def test_running_message_status_overrides_existing_assistant_item() -> None:
    timeline = _build_session_timeline(
        [
            _event(
                sequence=1,
                type_="user.message",
                message_id="msg_1",
                data={"content": [{"type": "text", "text": "hi"}]},
                source="user",
                actor_type="user",
            ),
            _event(
                sequence=2,
                type_="assistant.message_completed",
                message_id="msg_1",
                data={"content": [{"type": "text", "text": "old"}]},
                source="pi",
                actor_type="assistant",
            ),
            _event(
                sequence=3,
                type_="message.status_changed",
                message_id="msg_1",
                data={"from": "queued", "to": "running", "attempt": 2},
            ),
        ]
    )

    assistant = [item for item in timeline.items if item.type == "assistant_message"][0]
    assert assistant.status == "running"
    assert assistant.error_message is None


def test_failed_message_status_overrides_existing_assistant_item() -> None:
    timeline = _build_session_timeline(
        [
            _event(
                sequence=1,
                type_="user.message",
                message_id="msg_1",
                data={"content": [{"type": "text", "text": "hi"}]},
                source="user",
                actor_type="user",
            ),
            _event(
                sequence=2,
                type_="assistant.message_completed",
                message_id="msg_1",
                data={"content": [{"type": "text", "text": "partial"}]},
                source="pi",
                actor_type="assistant",
            ),
            _event(
                sequence=3,
                type_="message.status_changed",
                message_id="msg_1",
                data={"from": "running", "to": "failed", "error": {"message": "boom"}},
            ),
        ]
    )

    assistant = [item for item in timeline.items if item.type == "assistant_message"][0]
    assert assistant.status == "failed"
    assert assistant.error_message == "boom"
    assert assistant.content == [{"type": "text", "text": "partial"}]


def test_failed_message_status_synthesizes_assistant_error_placeholder() -> None:
    timeline = _build_session_timeline(
        [
            _event(
                sequence=1,
                type_="user.message",
                message_id="msg_1",
                data={"content": [{"type": "text", "text": "hi"}]},
                source="user",
                actor_type="user",
            ),
            _event(
                sequence=2,
                type_="message.status_changed",
                message_id="msg_1",
                data={
                    "from": "running",
                    "to": "failed",
                    "attempt": 1,
                    "error": {"message": "boom"},
                },
            ),
        ]
    )

    assert timeline.items[-1].type == "assistant_message"
    assert timeline.items[-1].message_id == "msg_1"
    assert timeline.items[-1].status == "failed"
    assert timeline.items[-1].error_message == "boom"


def test_timeline_ignores_tool_events_without_tool_call_id() -> None:
    timeline = _build_session_timeline(
        [
            _event(
                sequence=1,
                type_="tool.call_requested",
                message_id="msg_1",
                data={"tool_name": "read"},
            )
        ]
    )

    assert timeline.items == []


def test_timeline_tracks_tool_started_and_failed_states() -> None:
    timeline = _build_session_timeline(
        [
            _event(
                sequence=1,
                type_="tool.call_requested",
                message_id="msg_1",
                data={"tool_call_id": "call_1", "tool_name": "read"},
            ),
            _event(
                sequence=2,
                type_="tool.call_started",
                message_id="msg_1",
                data={"tool_call_id": "call_1", "tool_name": "read"},
            ),
            _event(
                sequence=3,
                type_="tool.call_failed",
                message_id="msg_1",
                data={
                    "tool_call_id": "call_1",
                    "tool_name": "read",
                    "error": "boom",
                },
            ),
        ]
    )

    tool_item = timeline.items[0]
    assert tool_item.type == "tool_call"
    assert tool_item.status == "failed"
    assert tool_item.result == "boom"
    assert tool_item.is_error is True


def test_timeline_status_without_user_anchor_appends_placeholder() -> None:
    timeline = _build_session_timeline(
        [
            _event(
                sequence=1,
                type_="message.status_changed",
                message_id="msg_1",
                data={"from": "queued", "to": "running"},
            )
        ]
    )

    assert len(timeline.items) == 1
    assert timeline.items[0].type == "assistant_message"
    assert timeline.items[0].message_id == "msg_1"


def test_timeline_filters_non_list_and_empty_content_shapes() -> None:
    non_list = _build_session_timeline(
        [
            _event(
                sequence=1,
                type_="assistant.message_completed",
                message_id="msg_1",
                data={"content": "not-a-list"},
                source="pi",
                actor_type="assistant",
            )
        ]
    )
    empty_blocks = _build_session_timeline(
        [
            _event(
                sequence=1,
                type_="assistant.message_completed",
                message_id="msg_1",
                data={
                    "content": [
                        "plain",
                        {"type": "text", "text": "  "},
                        {"role": "toolResult"},
                    ]
                },
                source="pi",
                actor_type="assistant",
            )
        ]
    )

    assert non_list.items == []
    assert empty_blocks.items[0].content == ["plain"]


def test_timeline_error_message_accepts_plain_string() -> None:
    timeline = _build_session_timeline(
        [
            _event(
                sequence=1,
                type_="message.status_changed",
                message_id="msg_1",
                data={"from": "running", "to": "failed", "error": "plain boom"},
            )
        ]
    )

    assert timeline.items[0].error_message == "plain boom"


def test_session_manifest_helpers_cover_missing_sections(monkeypatch) -> None:
    class FakeManifest:
        llm = None
        sandbox = None

    monkeypatch.setattr(
        sessions_module.AgentManifest,
        "from_stored_object",
        lambda manifest_json: FakeManifest(),
    )

    assert _resolve_session_llm_id({}, None, llm_api_key=None) is None
    assert _manifest_internet_access({}) is False
