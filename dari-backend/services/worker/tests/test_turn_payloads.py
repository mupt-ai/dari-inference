from __future__ import annotations

from agent_host.contracts import SessionTurnEvent
from app.workflow.turn.payloads import build_user_message, completed_turn_result


def test_build_user_message_builds_text_file_and_image_parts() -> None:
    message = build_user_message(
        [
            {"type": "text", "text": "hello"},
            {"type": "text", "text": ""},
            {
                "type": "file",
                "file_id": "file_123",
                "filename": "notes.txt",
                "workspace_path": ".dari/uploads/file_123/notes.txt",
                "content_type": "text/plain",
                "size_bytes": 10,
            },
            {
                "type": "image",
                "file_id": "file_img",
                "filename": "diagram.png",
                "workspace_path": ".dari/uploads/file_img/diagram.png",
                "content_type": "image/png",
                "bucket": "uploads",
                "storage_key": "files/file_img",
            },
        ]
    )

    assert message["role"] == "user"
    content = message["content"]
    assert content[0] == {"type": "text", "text": "hello"}
    assert content[1]["type"] == "text"
    assert "Attached file available" in content[1]["text"]
    assert "size_bytes: 10" in content[1]["text"]
    assert content[2]["type"] == "text"
    assert "This image is also included" in content[2]["text"]
    assert content[3] == {
        "type": "image",
        "mimeType": "image/png",
        "bucket": "uploads",
        "storageKey": "files/file_img",
        "fileId": "file_img",
    }


def test_build_user_message_defaults_to_empty_text_when_no_supported_content() -> None:
    assert build_user_message([{"type": "text", "text": ""}, {"type": "unknown"}]) == {
        "role": "user",
        "content": [{"type": "text", "text": ""}],
    }


def test_completed_turn_result_extracts_latest_agent_end_output_parts() -> None:
    result = completed_turn_result(
        [
            SessionTurnEvent(
                event_type="pi.agent_end",
                data={"messages": [{"role": "assistant", "content": []}]},
            ),
            SessionTurnEvent(
                event_type="pi.agent_end",
                data={
                    "messages": [
                        "bad",
                        {
                            "role": "assistant",
                            "content": [
                                {"type": "text", "text": "reply"},
                                {"type": "image", "text": "ignored"},
                            ],
                        },
                        {
                            "role": "toolResult",
                            "toolCallId": "tool_1",
                            "toolName": "lookup",
                            "content": [{"type": "text", "text": "tool reply"}],
                            "isError": True,
                        },
                    ]
                },
            ),
        ]
    )

    assert result.status == "completed"
    assert result.output == {
        "parts": [
            {"type": "text", "text": "reply"},
            {
                "type": "tool_result",
                "tool_call_id": "tool_1",
                "tool_name": "lookup",
                "content": [{"type": "text", "text": "tool reply"}],
                "is_error": True,
            },
        ]
    }


def test_completed_turn_result_extracts_latest_assistant_message_completed_parts() -> (
    None
):
    result = completed_turn_result(
        [
            SessionTurnEvent(
                event_type="pi.agent_end",
                data={
                    "messages": [
                        {
                            "role": "assistant",
                            "content": [{"type": "text", "text": "pi fallback"}],
                        }
                    ]
                },
            ),
            SessionTurnEvent(
                event_type="assistant.message_completed",
                data={"content": []},
            ),
            SessionTurnEvent(
                event_type="assistant.message_completed",
                data={
                    "content": [
                        {"type": "text", "text": "server reply"},
                        {"type": "image", "text": "ignored"},
                    ]
                },
            ),
        ]
    )

    assert result.status == "completed"
    assert result.output == {"parts": [{"type": "text", "text": "server reply"}]}


def test_completed_turn_result_uses_empty_parts_without_agent_end_messages() -> None:
    assert completed_turn_result([]).output == {"parts": []}
    assert completed_turn_result(
        [SessionTurnEvent(event_type="pi.agent_end", data={"messages": "bad"})]
    ).output == {"parts": []}
