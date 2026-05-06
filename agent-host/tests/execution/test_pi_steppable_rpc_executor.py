from __future__ import annotations

from agent_host.execution.pi.steppable_rpc_executor import _normalize_events


def test_normalize_events_compacts_agent_end_transcript() -> None:
    huge_tool_text = "x" * (256 * 1024)
    events = _normalize_events(
        [
            {
                "type": "agent_end",
                "messages": [
                    {
                        "role": "toolResult",
                        "toolCallId": "tool_1",
                        "content": [{"type": "text", "text": huge_tool_text}],
                    },
                    {
                        "role": "assistant",
                        "content": [{"type": "text", "text": "done"}],
                    },
                ],
            }
        ]
    )

    assert len(events) == 1
    assert events[0].event_type == "pi.agent_end"
    assert events[0].data == {
        "messages": [
            {"role": "assistant", "content": [{"type": "text", "text": "done"}]}
        ]
    }


def test_normalize_events_truncates_large_message_end_text() -> None:
    events = _normalize_events(
        [
            {
                "type": "message_end",
                "message": {
                    "role": "assistant",
                    "content": [{"type": "text", "text": "x" * (128 * 1024)}],
                },
            }
        ]
    )

    content = events[0].data["message"]["content"][0]["text"]
    assert len(content) < 128 * 1024
    assert "Event truncated by Dari" in content
