"""Tests for Pi-to-OpenAI response adapters."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import json

from app.adapters.egress_openai_chat import (
    assistant_message_payload,
    chat_completion_sse_events,
)


def test_assistant_message_payload_converts_tool_calls() -> None:
    payload = assistant_message_payload(
        {
            "content": [
                {
                    "type": "toolCall",
                    "id": "call_123",
                    "name": "lookup",
                    "arguments": {"query": "weather"},
                }
            ]
        }
    )

    assert payload == {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": "call_123",
                "type": "function",
                "function": {
                    "name": "lookup",
                    "arguments": '{"query":"weather"}',
                },
            }
        ],
    }


def test_sse_adapter_converts_tool_call_stream_events() -> None:
    asyncio.run(_test_sse_adapter_converts_tool_call_stream_events())


def test_sse_adapter_normalizes_runtime_errors() -> None:
    asyncio.run(_test_sse_adapter_normalizes_runtime_errors())


def test_sse_adapter_normalizes_pi_error_events() -> None:
    asyncio.run(_test_sse_adapter_normalizes_pi_error_events())


async def _test_sse_adapter_converts_tool_call_stream_events() -> None:
    frames = [
        frame
        async for frame in chat_completion_sse_events(
            request_id="req_123",
            model="openai/gpt-4.1-mini",
            events=_tool_events(),
            include_usage=False,
        )
    ]
    payloads = _sse_payloads("".join(frames))

    assert payloads[1]["choices"][0]["delta"] == {
        "tool_calls": [
            {
                "index": 0,
                "id": "",
                "type": "function",
                "function": {"name": "", "arguments": ""},
            }
        ]
    }
    assert payloads[2]["choices"][0]["delta"] == {
        "tool_calls": [
            {
                "index": 0,
                "function": {"arguments": '{"city"'},
            }
        ]
    }
    assert payloads[3]["choices"][0]["delta"] == {
        "tool_calls": [
            {
                "index": 0,
                "id": "call_123",
                "type": "function",
                "function": {
                    "name": "lookup",
                    "arguments": '{"city":"sf"}',
                },
            }
        ]
    }
    assert payloads[4]["choices"][0]["finish_reason"] == "tool_calls"


async def _test_sse_adapter_normalizes_runtime_errors() -> None:
    frames = [
        frame
        async for frame in chat_completion_sse_events(
            request_id="req_123",
            model="openai/gpt-4.1-mini",
            events=_failing_events(),
            include_usage=True,
        )
    ]
    text = "".join(frames)
    payloads = _sse_payloads(text)

    assert payloads[1]["choices"][0]["delta"] == {"content": "partial"}
    assert payloads[2]["choices"][0]["finish_reason"] == "error"
    assert payloads[2]["error"] == {
        "message": "Provider execution failed.",
        "type": "server_error",
        "code": "provider_execution_failed",
    }
    assert text.rstrip().endswith("data: [DONE]")


async def _test_sse_adapter_normalizes_pi_error_events() -> None:
    frames = [
        frame
        async for frame in chat_completion_sse_events(
            request_id="req_123",
            model="openai/gpt-4.1-mini",
            events=_pi_error_events(),
            include_usage=False,
        )
    ]
    text = "".join(frames)
    payloads = _sse_payloads(text)

    assert payloads[1]["choices"][0]["finish_reason"] == "error"
    assert payloads[1]["error"] == {
        "message": "Provider execution failed.",
        "type": "server_error",
        "code": "provider_bad_request",
        "metadata": {"provider_name": "OpenAI"},
    }
    assert text.rstrip().endswith("data: [DONE]")


async def _tool_events() -> AsyncIterator[dict[str, object]]:
    message = {
        "content": [
            {
                "type": "toolCall",
                "id": "call_123",
                "name": "lookup",
                "arguments": {"city": "sf"},
            }
        ],
        "usage": {"input": 1, "output": 1, "totalTokens": 2},
        "stopReason": "toolUse",
    }
    yield {"type": "toolcall_start", "contentIndex": 0, "partial": message}
    yield {
        "type": "toolcall_delta",
        "contentIndex": 0,
        "delta": '{"city"',
        "partial": message,
    }
    yield {
        "type": "toolcall_end",
        "contentIndex": 0,
        "toolCall": {
            "type": "toolCall",
            "id": "call_123",
            "name": "lookup",
            "arguments": {"city": "sf"},
        },
        "partial": message,
    }
    yield {"type": "done", "reason": "toolUse", "message": message}


async def _failing_events() -> AsyncIterator[dict[str, object]]:
    yield {"type": "text_delta", "contentIndex": 0, "delta": "partial"}
    raise RuntimeError("upstream failed")


async def _pi_error_events() -> AsyncIterator[dict[str, object]]:
    yield {
        "type": "error",
        "error": {
            "message": "Provider returned error",
            "code": "provider_bad_request",
            "metadata": {"provider_name": "OpenAI"},
            "usage": {"input": 0, "output": 0, "totalTokens": 0},
        },
    }


def _sse_payloads(text: str) -> list[dict[str, object]]:
    payloads: list[dict[str, object]] = []
    for frame in text.split("\n\n"):
        if not frame.startswith("data: "):
            continue
        data = frame.removeprefix("data: ")
        if data == "[DONE]":
            continue
        decoded = json.loads(data)
        assert isinstance(decoded, dict)
        payloads.append(decoded)
    return payloads
