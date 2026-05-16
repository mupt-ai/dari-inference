from __future__ import annotations

from agent_host.contracts.helpers.json_payloads import minified_json_dumps, utf8_size
from agent_host.execution.pi import steppable_rpc_executor as module
from agent_host.execution.pi.steppable_rpc_executor import _normalize_events


def test_normalize_events_truncates_large_pi_event_payloads() -> None:
    events = _normalize_events(
        [
            {
                "type": "agent_end",
                "messages": [
                    {
                        "role": "toolResult",
                        "content": "x" * (module._MAX_EVENT_PAYLOAD_BYTES + 10),
                    }
                ],
            }
        ]
    )

    assert len(events) == 1
    event = events[0]
    assert event.event_type == "pi.agent_end"
    assert event.data["_dariTruncated"] is True
    assert event.data["originalBytes"] > module._MAX_EVENT_PAYLOAD_BYTES
    content = event.data["messages"][0]["content"]
    assert content.startswith("x" * 100)
    assert "Event field truncated by Dari" in content
    assert utf8_size(minified_json_dumps(event.data)) < module._MAX_EVENT_PAYLOAD_BYTES


def test_normalize_events_replaces_still_oversized_event_with_preview() -> None:
    events = _normalize_events(
        [
            {
                "type": "agent_end",
                "metadata": {f"key_{index}": "value" for index in range(20_000)},
            }
        ]
    )

    event = events[0]
    assert event.event_type == "pi.agent_end"
    assert event.data["_dariTruncated"] is True
    assert event.data["originalBytes"] > module._MAX_EVENT_PAYLOAD_BYTES
    assert "preview" in event.data
    assert utf8_size(minified_json_dumps(event.data)) < module._MAX_EVENT_PAYLOAD_BYTES


def test_normalize_events_includes_metadata_in_size_check() -> None:
    events = _normalize_events(
        [
            {
                "type": "agent_end",
                "metadata": {
                    f"key_{index}": "x" * module._MAX_EVENT_FIELD_BYTES
                    for index in range(8)
                },
            }
        ]
    )

    event = events[0]
    assert event.event_type == "pi.agent_end"
    assert event.data["_dariTruncated"] is True
    assert "preview" in event.data
    assert utf8_size(minified_json_dumps(event.data)) < module._MAX_EVENT_PAYLOAD_BYTES
