"""PI <-> OpenAI Responses payload and event mapping helpers."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from agent_host.contracts import (
    PiNormalizedAssistantEvent,
    PiPreparedProviderRequest,
)


@dataclass(frozen=True, slots=True)
class OpenAIResponsesRequest:
    """OpenAI Responses call details derived from a PI provider request."""

    base_url: str | None
    extra_headers: dict[str, str]
    create_params: dict[str, object]


def build_openai_responses_request(
    provider_request: PiPreparedProviderRequest,
) -> OpenAIResponsesRequest:
    """Translate one prepared PI provider request into an OpenAI SDK call."""
    model_json = provider_request.model_json
    context_json = provider_request.context_json
    options_json = provider_request.options_json

    create_params: dict[str, object] = {
        "model": _require_string(model_json, "id"),
        "input": _convert_openai_responses_messages(model_json, context_json),
        "store": False,
    }

    session_id = _string_or_none(options_json.get("sessionId"))
    cache_retention = _string_or_none(options_json.get("cacheRetention")) or "short"
    if session_id is not None and cache_retention != "none":
        create_params["prompt_cache_key"] = session_id
        if cache_retention == "long" and "api.openai.com" in (
            _string_or_none(model_json.get("baseUrl")) or ""
        ):
            create_params["prompt_cache_retention"] = "24h"

    max_tokens = _int_or_none(options_json.get("maxTokens"))
    if max_tokens is not None:
        create_params["max_output_tokens"] = max_tokens

    temperature = _float_or_none(options_json.get("temperature"))
    if temperature is not None:
        create_params["temperature"] = temperature

    metadata = options_json.get("metadata")
    if isinstance(metadata, dict):
        create_params["metadata"] = metadata

    tools = _convert_openai_responses_tools(context_json)
    if tools:
        create_params["tools"] = tools

    if model_json.get("reasoning") is True:
        reasoning_effort = _string_or_none(options_json.get("reasoning"))
        if reasoning_effort is not None:
            create_params["reasoning"] = {
                "effort": reasoning_effort,
                "summary": "auto",
            }
            create_params["include"] = ["reasoning.encrypted_content"]
        else:
            create_params["reasoning"] = {"effort": "none"}

    return OpenAIResponsesRequest(
        base_url=_string_or_none(model_json.get("baseUrl")),
        extra_headers={
            **_coerce_str_dict(model_json.get("headers")),
            **_coerce_str_dict(options_json.get("headers")),
        },
        create_params=create_params,
    )


def build_normalized_events(
    response_json: dict[str, object],
) -> tuple[PiNormalizedAssistantEvent, ...]:
    """Convert one OpenAI Responses payload into PI-normalized events."""
    events: list[PiNormalizedAssistantEvent] = [
        PiNormalizedAssistantEvent(event_json={"type": "start"})
    ]
    content_index = 0
    saw_tool_call = False

    for item in _coerce_dict_list(response_json.get("output")):
        item_type = _string_or_none(item.get("type"))
        if item_type == "reasoning":
            text = _render_reasoning_summary(item)
            if text:
                events.append(
                    PiNormalizedAssistantEvent(
                        event_json={
                            "type": "thinking_start",
                            "contentIndex": content_index,
                        }
                    )
                )
                events.append(
                    PiNormalizedAssistantEvent(
                        event_json={
                            "type": "thinking_delta",
                            "contentIndex": content_index,
                            "delta": text,
                        }
                    )
                )
                events.append(
                    PiNormalizedAssistantEvent(
                        event_json={
                            "type": "thinking_end",
                            "contentIndex": content_index,
                            "contentSignature": json.dumps(
                                item,
                                separators=(",", ":"),
                                sort_keys=True,
                            ),
                        }
                    )
                )
                content_index += 1
            continue

        if item_type == "message":
            text = _render_response_message(item)
            if text is None:
                continue
            events.append(
                PiNormalizedAssistantEvent(
                    event_json={
                        "type": "text_start",
                        "contentIndex": content_index,
                    }
                )
            )
            if text:
                events.append(
                    PiNormalizedAssistantEvent(
                        event_json={
                            "type": "text_delta",
                            "contentIndex": content_index,
                            "delta": text,
                        }
                    )
                )
            events.append(
                PiNormalizedAssistantEvent(
                    event_json={
                        "type": "text_end",
                        "contentIndex": content_index,
                        "contentSignature": _encode_text_signature(item),
                    }
                )
            )
            content_index += 1
            continue

        if item_type == "function_call":
            tool_name = _string_or_none(item.get("name"))
            call_id = _string_or_none(item.get("call_id"))
            if tool_name is None or call_id is None:
                continue
            item_id = _string_or_none(item.get("id"))
            tool_call_id = call_id if item_id is None else f"{call_id}|{item_id}"
            saw_tool_call = True
            events.append(
                PiNormalizedAssistantEvent(
                    event_json={
                        "type": "toolcall_start",
                        "contentIndex": content_index,
                        "id": tool_call_id,
                        "toolName": tool_name,
                    }
                )
            )
            arguments = _string_or_none(item.get("arguments")) or "{}"
            if arguments:
                events.append(
                    PiNormalizedAssistantEvent(
                        event_json={
                            "type": "toolcall_delta",
                            "contentIndex": content_index,
                            "delta": arguments,
                        }
                    )
                )
            events.append(
                PiNormalizedAssistantEvent(
                    event_json={
                        "type": "toolcall_end",
                        "contentIndex": content_index,
                    }
                )
            )
            content_index += 1

    reason = _map_openai_stop_reason(_string_or_none(response_json.get("status")))
    if saw_tool_call and reason == "stop":
        reason = "toolUse"
    events.append(
        PiNormalizedAssistantEvent(
            event_json={
                "type": "done",
                "reason": reason,
                "usage": _build_usage(response_json),
            }
        )
    )
    return tuple(events)


def build_error_events(
    error_message: str,
) -> tuple[PiNormalizedAssistantEvent, ...]:
    """Wrap one provider failure in the PI error event shape."""
    return (
        PiNormalizedAssistantEvent(
            event_json={
                "type": "error",
                "reason": "error",
                "errorMessage": error_message,
                "usage": _zero_usage(),
            }
        ),
    )


def _convert_openai_responses_messages(
    model_json: dict,
    context_json: dict,
) -> list[dict[str, object]]:
    messages: list[dict[str, object]] = []
    system_prompt = _string_or_none(context_json.get("systemPrompt"))
    if system_prompt:
        messages.append(
            {
                "role": "developer"
                if model_json.get("reasoning") is True
                else "system",
                "content": system_prompt,
            }
        )

    for index, message in enumerate(_coerce_dict_list(context_json.get("messages"))):
        role = _string_or_none(message.get("role"))
        if role == "user":
            converted = _convert_user_message(message)
            if converted is not None:
                messages.append(converted)
            continue

        if role == "assistant":
            messages.extend(_convert_assistant_message(message, index=index))
            continue

        if role == "toolResult":
            converted = _convert_tool_result_message(message)
            if converted is not None:
                messages.append(converted)

    return _deduplicate_replayed_tool_items(messages)


def _deduplicate_replayed_tool_items(
    messages: list[dict[str, object]],
) -> list[dict[str, object]]:
    """Drop duplicate replayed tool calls/results before provider submission.

    Legacy or retried PI session snapshots may contain both lifecycle messages
    and persisted session-log messages for the same completed turn. Replaying
    both copies to OpenAI-compatible providers is invalid when they contain tool
    calls, because tool-use/function-call IDs must be unique within one request.
    """
    output: list[dict[str, object]] = []
    seen_call_ids: set[str] = set()
    seen_output_call_ids: set[str] = set()
    for message in messages:
        item_type = _string_or_none(message.get("type"))
        if item_type == "function_call":
            call_id = _string_or_none(message.get("call_id"))
            if call_id is not None:
                if call_id in seen_call_ids:
                    continue
                seen_call_ids.add(call_id)
        elif item_type == "function_call_output":
            call_id = _string_or_none(message.get("call_id"))
            if call_id is not None:
                if call_id in seen_output_call_ids:
                    continue
                seen_output_call_ids.add(call_id)
        output.append(message)
    return output


def _convert_user_message(
    message: dict[str, object],
) -> dict[str, object] | None:
    content = message.get("content")
    if isinstance(content, str):
        return {
            "role": "user",
            "content": [{"type": "input_text", "text": content}],
        }

    parts: list[dict[str, object]] = []
    for item in _coerce_dict_list(content):
        item_type = _string_or_none(item.get("type"))
        if item_type == "text":
            text = _string_or_none(item.get("text"))
            if text:
                parts.append({"type": "input_text", "text": text})
        elif item_type == "image":
            mime_type = _string_or_none(item.get("mimeType"))
            data = _string_or_none(item.get("data"))
            if mime_type and data:
                parts.append(
                    {
                        "type": "input_image",
                        "detail": "auto",
                        "image_url": f"data:{mime_type};base64,{data}",
                    }
                )

    if not parts:
        return None
    return {"role": "user", "content": parts}


def _convert_assistant_message(
    message: dict[str, object],
    *,
    index: int,
) -> list[dict[str, object]]:
    output: list[dict[str, object]] = []
    for block in _coerce_dict_list(message.get("content")):
        block_type = _string_or_none(block.get("type"))
        if block_type == "thinking":
            signature = _string_or_none(block.get("thinkingSignature"))
            if signature and signature.startswith("{"):
                try:
                    parsed = json.loads(signature)
                except json.JSONDecodeError:
                    parsed = None
                if isinstance(parsed, dict):
                    sanitized = _sanitize_replayed_reasoning_item(parsed)
                    if sanitized is not None:
                        output.append(sanitized)
            continue

        if block_type == "text":
            text = _string_or_none(block.get("text"))
            if text is None:
                continue
            text_signature = _parse_text_signature(
                _string_or_none(block.get("textSignature"))
            )
            message_id = text_signature.get("id") or f"msg_{index}"
            if len(message_id) > 64:
                message_id = f"msg_{_short_hash(message_id)}"
            message_item: dict[str, object] = {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": text, "annotations": []}],
                "status": "completed",
                "id": message_id,
            }
            phase = text_signature.get("phase")
            if phase in {"commentary", "final_answer"}:
                message_item["phase"] = phase
            output.append(message_item)
            continue

        if block_type == "toolCall":
            tool_name = _string_or_none(block.get("name"))
            tool_call_id = _string_or_none(block.get("id"))
            if tool_name is None or tool_call_id is None:
                continue
            call_id, item_id = _split_tool_call_id(tool_call_id)
            item: dict[str, object] = {
                "type": "function_call",
                "call_id": call_id,
                "name": tool_name,
                "arguments": json.dumps(
                    block.get("arguments"),
                    separators=(",", ":"),
                    sort_keys=True,
                ),
            }
            if item_id is not None:
                item["id"] = item_id
            output.append(item)

    return output


def _convert_tool_result_message(
    message: dict[str, object],
) -> dict[str, object] | None:
    tool_call_id = _string_or_none(message.get("toolCallId"))
    if tool_call_id is None:
        return None

    text_parts: list[str] = []
    image_parts: list[dict[str, object]] = []
    for block in _coerce_dict_list(message.get("content")):
        block_type = _string_or_none(block.get("type"))
        if block_type == "text":
            text = _string_or_none(block.get("text"))
            if text:
                text_parts.append(text)
        elif block_type == "image":
            mime_type = _string_or_none(block.get("mimeType"))
            data = _string_or_none(block.get("data"))
            if mime_type and data:
                image_parts.append(
                    {
                        "type": "input_image",
                        "detail": "auto",
                        "image_url": f"data:{mime_type};base64,{data}",
                    }
                )

    if image_parts:
        output: str | list[dict[str, object]]
        if text_parts:
            output = [{"type": "input_text", "text": "\n".join(text_parts)}]
            output.extend(image_parts)
        else:
            output = image_parts
    else:
        output = "\n".join(text_parts) if text_parts else "(see attached image)"

    call_id, _ = _split_tool_call_id(tool_call_id)
    return {
        "type": "function_call_output",
        "call_id": call_id,
        "output": output,
    }


def _convert_openai_responses_tools(context_json: dict) -> list[dict[str, object]]:
    tools: list[dict[str, object]] = []
    for tool in _coerce_dict_list(context_json.get("tools")):
        name = _string_or_none(tool.get("name"))
        description = _string_or_none(tool.get("description"))
        parameters = tool.get("parameters")
        if name is None or description is None or not isinstance(parameters, dict):
            continue
        tools.append(
            {
                "type": "function",
                "name": name,
                "description": description,
                "parameters": parameters,
                "strict": False,
            }
        )
    return tools


def _sanitize_replayed_reasoning_item(
    item: dict[str, object],
) -> dict[str, object] | None:
    """Drop response-only fields before replaying one reasoning item."""
    if _string_or_none(item.get("type")) != "reasoning":
        return None

    sanitized: dict[str, object] = {"type": "reasoning"}
    item_id = _string_or_none(item.get("id"))
    if item_id is not None:
        sanitized["id"] = item_id

    encrypted_content = _string_or_none(item.get("encrypted_content"))
    if encrypted_content is not None:
        sanitized["encrypted_content"] = encrypted_content

    # OpenAI requires the reasoning item to include `summary`, even when it is
    # an empty list for pure tool-use turns.
    sanitized["summary"] = [
        summary_item
        for summary_item in (
            _coerce_str_dict(summary)
            for summary in _coerce_dict_list(item.get("summary"))
        )
        if summary_item
    ]

    return sanitized if len(sanitized) > 1 else None


def _render_reasoning_summary(item: dict[str, object]) -> str:
    summaries: list[str] = []
    for summary in _coerce_dict_list(item.get("summary")):
        text = _string_or_none(summary.get("text"))
        if text:
            summaries.append(text)
    return "\n\n".join(summaries)


def _render_response_message(item: dict[str, object]) -> str | None:
    parts: list[str] = []
    for content in _coerce_dict_list(item.get("content")):
        content_type = _string_or_none(content.get("type"))
        if content_type == "output_text":
            text = _string_or_none(content.get("text"))
        elif content_type == "refusal":
            text = _string_or_none(content.get("refusal"))
        else:
            text = None
        if text:
            parts.append(text)
    if not parts and item.get("content") is not None:
        return ""
    if not parts:
        return None
    return "".join(parts)


def _encode_text_signature(item: dict[str, object]) -> str | None:
    item_id = _string_or_none(item.get("id"))
    if item_id is None:
        return None
    payload: dict[str, object] = {"v": 1, "id": item_id}
    phase = _string_or_none(item.get("phase"))
    if phase in {"commentary", "final_answer"}:
        payload["phase"] = phase
    return json.dumps(payload, separators=(",", ":"), sort_keys=True)


def _build_usage(response_json: dict[str, object]) -> dict[str, object]:
    usage_json = response_json.get("usage")
    if not isinstance(usage_json, dict):
        return _zero_usage()

    input_tokens = _int_or_zero(usage_json.get("input_tokens"))
    output_tokens = _int_or_zero(usage_json.get("output_tokens"))
    total_tokens = _int_or_zero(usage_json.get("total_tokens"))
    input_details = usage_json.get("input_tokens_details")
    cached_tokens = 0
    if isinstance(input_details, dict):
        cached_tokens = _int_or_zero(input_details.get("cached_tokens"))

    return {
        "input": max(input_tokens - cached_tokens, 0),
        "output": output_tokens,
        "cacheRead": cached_tokens,
        "cacheWrite": 0,
        "totalTokens": total_tokens,
        "cost": {
            "input": 0,
            "output": 0,
            "cacheRead": 0,
            "cacheWrite": 0,
            "total": 0,
        },
    }


def _zero_usage() -> dict[str, object]:
    return {
        "input": 0,
        "output": 0,
        "cacheRead": 0,
        "cacheWrite": 0,
        "totalTokens": 0,
        "cost": {
            "input": 0,
            "output": 0,
            "cacheRead": 0,
            "cacheWrite": 0,
            "total": 0,
        },
    }


def _parse_text_signature(signature: str | None) -> dict[str, str]:
    if not signature:
        return {}
    if signature.startswith("{"):
        try:
            parsed = json.loads(signature)
        except json.JSONDecodeError:
            return {}
        if isinstance(parsed, dict) and parsed.get("v") == 1:
            normalized: dict[str, str] = {}
            item_id = _string_or_none(parsed.get("id"))
            phase = _string_or_none(parsed.get("phase"))
            if item_id is not None:
                normalized["id"] = item_id
            if phase in {"commentary", "final_answer"}:
                normalized["phase"] = phase
            return normalized
    return {"id": signature}


def _map_openai_stop_reason(status: str | None) -> str:
    if status in {None, "completed", "in_progress", "queued"}:
        return "stop"
    if status == "incomplete":
        return "length"
    if status in {"failed", "cancelled"}:
        return "error"
    raise RuntimeError(f"Unhandled OpenAI Responses status {status!r}.")


def _split_tool_call_id(tool_call_id: str) -> tuple[str, str | None]:
    if "|" not in tool_call_id:
        return tool_call_id, None
    call_id, item_id = tool_call_id.split("|", 1)
    return call_id, item_id or None


def _short_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]


def _coerce_dict_list(value: object) -> list[dict[str, object]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _coerce_str_dict(value: object) -> dict[str, str]:
    if not isinstance(value, dict):
        return {}
    result: dict[str, str] = {}
    for key, item in value.items():
        if isinstance(key, str) and isinstance(item, str):
            result[key] = item
    return result


def _require_string(payload: dict, key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value:
        raise RuntimeError(f"Expected non-empty string field {key!r}.")
    return value


def _string_or_none(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _int_or_none(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    return value if isinstance(value, int) else None


def _int_or_zero(value: object) -> int:
    resolved = _int_or_none(value)
    return 0 if resolved is None else resolved


def _float_or_none(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    return None
