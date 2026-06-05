"""Translate pi-ai assistant messages/events into OpenAI-compatible responses."""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator

from app.core.pi_executor import ProviderExecutionError


def chat_completion_response(
    *,
    request_id: str,
    model: str,
    message: dict[str, object],
) -> dict[str, object]:
    """Build an OpenAI-compatible non-streaming chat completion response."""
    assistant_message = assistant_message_payload(message)
    return {
        "id": _completion_id(request_id),
        "object": "chat.completion",
        "created": _created_seconds(message),
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": assistant_message,
                "finish_reason": finish_reason(message),
            }
        ],
        "usage": usage_payload(message),
    }


async def chat_completion_sse_events(
    *,
    request_id: str,
    model: str,
    events: AsyncIterator[dict[str, object]],
    include_usage: bool,
) -> AsyncIterator[str]:
    """Yield OpenAI-compatible SSE frames from Pi assistant events."""
    completion_id = _completion_id(request_id)
    created = int(time.time())
    final_message: dict[str, object] | None = None

    yield _sse(
        _chunk(
            completion_id=completion_id,
            created=created,
            model=model,
            delta={"role": "assistant"},
            finish_reason=None,
        )
    )

    try:
        async for event in events:
            event_type = event.get("type")
            if event_type == "text_delta":
                delta = event.get("delta")
                if isinstance(delta, str) and delta:
                    yield _sse(
                        _chunk(
                            completion_id=completion_id,
                            created=created,
                            model=model,
                            delta={"content": delta},
                            finish_reason=None,
                        )
                    )
            elif event_type == "toolcall_start":
                index = _event_content_index(event)
                yield _sse(
                    _chunk(
                        completion_id=completion_id,
                        created=created,
                        model=model,
                        delta={"tool_calls": [_tool_call_start_delta(index, event)]},
                        finish_reason=None,
                    )
                )
            elif event_type == "toolcall_delta":
                index = _event_content_index(event)
                delta = event.get("delta")
                if isinstance(delta, str) and delta:
                    yield _sse(
                        _chunk(
                            completion_id=completion_id,
                            created=created,
                            model=model,
                            delta={
                                "tool_calls": [_tool_call_arguments_delta(index, delta)]
                            },
                            finish_reason=None,
                        )
                    )
            elif event_type == "toolcall_end":
                index = _event_content_index(event)
                tool_call = event.get("toolCall")
                if isinstance(tool_call, dict):
                    yield _sse(
                        _chunk(
                            completion_id=completion_id,
                            created=created,
                            model=model,
                            delta={
                                "tool_calls": [_tool_call_end_delta(index, tool_call)]
                            },
                            finish_reason=None,
                        )
                    )
            elif event_type == "done":
                message = event.get("message")
                if isinstance(message, dict):
                    final_message = message
                yield _sse(
                    _chunk(
                        completion_id=completion_id,
                        created=created,
                        model=model,
                        delta={},
                        finish_reason=finish_reason(final_message or {}),
                    )
                )
            elif event_type == "error":
                error = event.get("error")
                yield _sse(
                    _error_chunk(
                        completion_id=completion_id,
                        created=created,
                        model=model,
                        message=_error_message(error),
                        code=_error_code(error),
                    )
                )
    except ProviderExecutionError as exc:
        yield _sse(
            _error_chunk(
                completion_id=completion_id,
                created=created,
                model=model,
                message="Provider execution failed.",
                code=exc.code,
            )
        )
        yield "data: [DONE]\n\n"
        return
    except RuntimeError:
        yield _sse(
            _error_chunk(
                completion_id=completion_id,
                created=created,
                model=model,
                message="Provider execution failed.",
                code="provider_execution_failed",
            )
        )
        yield "data: [DONE]\n\n"
        return

    if include_usage and final_message is not None:
        yield _sse(
            {
                "id": completion_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": model,
                "choices": [],
                "usage": usage_payload(final_message),
            }
        )
    yield "data: [DONE]\n\n"


def assistant_message_payload(message: dict[str, object]) -> dict[str, object]:
    """Build the OpenAI assistant message from a Pi assistant message."""
    text_parts: list[str] = []
    tool_calls: list[dict[str, object]] = []

    content = message.get("content")
    if isinstance(content, list):
        for item in content:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "text" and isinstance(item.get("text"), str):
                text_parts.append(str(item["text"]))
            elif item.get("type") == "toolCall":
                tool_calls.append(_tool_call_message(item, len(tool_calls)))

    payload: dict[str, object] = {
        "role": "assistant",
        "content": None if tool_calls and not text_parts else "".join(text_parts),
    }
    if tool_calls:
        payload["tool_calls"] = tool_calls
    return payload


def usage_payload(message: dict[str, object]) -> dict[str, int]:
    """Translate Pi usage into OpenAI-compatible usage counters."""
    usage = message.get("usage")
    if not isinstance(usage, dict):
        return {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}

    prompt_tokens = _int_usage(usage.get("input"))
    completion_tokens = _int_usage(usage.get("output"))
    total_tokens = _int_usage(usage.get("totalTokens")) or (
        prompt_tokens + completion_tokens
    )
    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
    }


def finish_reason(message: dict[str, object]) -> str:
    """Map Pi stopReason to OpenAI finish_reason."""
    stop_reason = message.get("stopReason")
    if stop_reason == "length":
        return "length"
    if stop_reason == "toolUse":
        return "tool_calls"
    if stop_reason in {"error", "aborted"}:
        return "error"
    return "stop"


def _completion_id(request_id: str) -> str:
    suffix = request_id or "unknown"
    return f"chatcmpl-{suffix}"


def _created_seconds(message: dict[str, object]) -> int:
    timestamp = message.get("timestamp")
    if isinstance(timestamp, int) and timestamp > 0:
        return timestamp // 1000
    return int(time.time())


def _chunk(
    *,
    completion_id: str,
    created: int,
    model: str,
    delta: dict[str, object],
    finish_reason: str | None,
) -> dict[str, object]:
    return {
        "id": completion_id,
        "object": "chat.completion.chunk",
        "created": created,
        "model": model,
        "choices": [
            {
                "index": 0,
                "delta": delta,
                "finish_reason": finish_reason,
            }
        ],
    }


def _error_chunk(
    *,
    completion_id: str,
    created: int,
    model: str,
    message: str,
    code: str,
) -> dict[str, object]:
    payload = _chunk(
        completion_id=completion_id,
        created=created,
        model=model,
        delta={},
        finish_reason="error",
    )
    payload["error"] = {
        "message": message or "Provider execution failed.",
        "type": "server_error",
        "code": code,
    }
    return payload


def _error_message(error: object) -> str:
    del error
    return "Provider execution failed."


def _error_code(error: object) -> str:
    if isinstance(error, dict):
        value = error.get("code")
        if isinstance(value, str) and value:
            return value
    return "provider_execution_failed"


def _sse(payload: dict[str, object]) -> str:
    return f"data: {json.dumps(payload, separators=(',', ':'))}\n\n"


def _tool_call_message(item: dict[str, object], index: int) -> dict[str, object]:
    arguments = item.get("arguments")
    return {
        "id": _string_or_default(item.get("id"), f"call_{index}"),
        "type": "function",
        "function": {
            "name": _string_or_default(item.get("name"), ""),
            "arguments": json.dumps(
                arguments if isinstance(arguments, dict) else {},
                separators=(",", ":"),
            ),
        },
    }


def _tool_call_start_delta(
    index: int,
    event: dict[str, object],
) -> dict[str, object]:
    tool_call = _event_tool_call(event, index)
    return {
        "index": index,
        "id": _string_or_default(tool_call.get("id"), ""),
        "type": "function",
        "function": {
            "name": _string_or_default(tool_call.get("name"), ""),
            "arguments": "",
        },
    }


def _tool_call_arguments_delta(index: int, delta: str) -> dict[str, object]:
    return {
        "index": index,
        "function": {"arguments": delta},
    }


def _tool_call_end_delta(
    index: int,
    tool_call: dict[str, object],
) -> dict[str, object]:
    return {
        "index": index,
        "id": _string_or_default(tool_call.get("id"), ""),
        "type": "function",
        "function": {
            "name": _string_or_default(tool_call.get("name"), ""),
            "arguments": json.dumps(
                tool_call.get("arguments")
                if isinstance(tool_call.get("arguments"), dict)
                else {},
                separators=(",", ":"),
            ),
        },
    }


def _event_content_index(event: dict[str, object]) -> int:
    value = event.get("contentIndex")
    return value if isinstance(value, int) else 0


def _event_tool_call(event: dict[str, object], index: int) -> dict[str, object]:
    tool_call = event.get("toolCall")
    if isinstance(tool_call, dict):
        return tool_call

    partial = event.get("partial")
    if not isinstance(partial, dict):
        return {}
    content = partial.get("content")
    if not isinstance(content, list) or index >= len(content):
        return {}
    item = content[index]
    if isinstance(item, dict) and item.get("type") == "toolCall":
        return item
    return {}


def _int_usage(value: object) -> int:
    return value if isinstance(value, int) and value >= 0 else 0


def _string_or_default(value: object, default: str) -> str:
    return value if isinstance(value, str) else default
