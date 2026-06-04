"""Translate normalized router requests into pi-ai runner payloads."""

from __future__ import annotations

import json
import time

from app.core.model_registry import ResolvedModel
from app.schemas.routing import NormalizedMessage, NormalizedRoutingRequest


def build_pi_context(
    request: NormalizedRoutingRequest,
    model: ResolvedModel,
) -> dict[str, object]:
    """Build a Pi Context from normalized chat messages."""
    system_parts: list[str] = []
    messages: list[dict[str, object]] = []
    timestamp = int(time.time() * 1000)

    for message in request.messages:
        if message.role == "system":
            system_text = _message_text(message)
            if system_text:
                system_parts.append(system_text)
            continue
        messages.extend(_message_to_pi_messages(message, model, timestamp))

    context: dict[str, object] = {"messages": messages}
    if system_parts:
        context["systemPrompt"] = "\n\n".join(system_parts)
    if request.tools:
        context["tools"] = list(request.tools)
    return context


def build_pi_options(
    request: NormalizedRoutingRequest,
    *,
    provider_api_key: str | None,
) -> dict[str, object]:
    """Build pi-ai SimpleStreamOptions from normalized request fields."""
    options: dict[str, object] = {
        "metadata": {
            **(request.metadata or {}),
            **({"user": request.user} if request.user else {}),
            "request_id": request.request_id,
        }
    }
    if request.temperature is not None:
        options["temperature"] = request.temperature
    if request.top_p is not None:
        options["topP"] = request.top_p
    if request.frequency_penalty is not None:
        options["frequencyPenalty"] = request.frequency_penalty
    if request.max_tokens is not None:
        options["maxTokens"] = request.max_tokens
    if request.stop is not None:
        options["stop"] = (
            list(request.stop) if isinstance(request.stop, tuple) else request.stop
        )
    if request.tool_choice is not None:
        options["toolChoice"] = request.tool_choice
    if request.response_format is not None:
        options["responseFormat"] = request.response_format
    if request.reasoning_effort is not None:
        options["reasoning"] = request.reasoning_effort
    if provider_api_key:
        options["apiKey"] = provider_api_key
    return options


def _message_to_pi_messages(
    message: NormalizedMessage,
    model: ResolvedModel,
    timestamp: int,
) -> list[dict[str, object]]:
    if message.role == "user":
        return [
            {
                "role": "user",
                "content": _user_content(message.content),
                "timestamp": timestamp,
            }
        ]
    if message.role == "assistant":
        return [
            {
                "role": "assistant",
                "content": _assistant_content(message),
                "api": model.api,
                "provider": model.provider,
                "model": model.model_id,
                "usage": _zero_usage(),
                "stopReason": "stop",
                "timestamp": timestamp,
            }
        ]
    if message.role == "tool":
        return [
            {
                "role": "toolResult",
                "toolCallId": message.tool_call_id or "",
                "toolName": _tool_name(message),
                "content": _tool_result_content(message.content),
                "isError": False,
                "timestamp": timestamp,
            }
        ]
    return []


def _user_content(
    value: str | list[dict[str, object]] | None,
) -> str | list[dict[str, object]]:
    if value is None:
        return ""
    if isinstance(value, str):
        return value

    content: list[dict[str, object]] = []
    for part in value:
        converted = _content_part(part)
        if converted is not None:
            content.append(converted)
    return content


def _assistant_content(message: NormalizedMessage) -> list[dict[str, object]]:
    content: list[dict[str, object]] = []
    text = _message_text(message)
    if text:
        content.append({"type": "text", "text": text})

    for tool_call in message.tool_calls:
        function = tool_call.get("function")
        if not isinstance(function, dict):
            continue
        name = function.get("name")
        if not isinstance(name, str) or not name:
            continue
        arguments = _tool_arguments(function.get("arguments"))
        tool_call_id = tool_call.get("id")
        content.append(
            {
                "type": "toolCall",
                "id": tool_call_id if isinstance(tool_call_id, str) else "",
                "name": name,
                "arguments": arguments,
            }
        )

    if not content:
        content.append({"type": "text", "text": ""})
    return content


def _tool_result_content(
    value: str | list[dict[str, object]] | None,
) -> list[dict[str, object]]:
    if value is None:
        return []
    if isinstance(value, str):
        return [{"type": "text", "text": value}]

    content: list[dict[str, object]] = []
    for part in value:
        converted = _content_part(part)
        if converted is not None:
            content.append(converted)
    return content


def _content_part(part: dict[str, object]) -> dict[str, object] | None:
    part_type = part.get("type")
    if part_type == "text":
        text = part.get("text")
        return {"type": "text", "text": text if isinstance(text, str) else ""}
    if part_type == "image_url":
        image_url = part.get("image_url")
        if not isinstance(image_url, dict):
            return None
        url = image_url.get("url")
        if not isinstance(url, str) or not url.startswith("data:"):
            return None
        return _data_url_to_image_content(url)
    return None


def _data_url_to_image_content(url: str) -> dict[str, object] | None:
    header, separator, data = url.partition(",")
    if separator != "," or not data:
        return None
    mime_prefix = "data:"
    base64_suffix = ";base64"
    if not header.startswith(mime_prefix) or not header.endswith(base64_suffix):
        return None
    mime_type = header[len(mime_prefix) : -len(base64_suffix)]
    if not mime_type:
        return None
    return {"type": "image", "mimeType": mime_type, "data": data}


def _message_text(message: NormalizedMessage) -> str:
    value = message.content
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    text_parts: list[str] = []
    for part in value:
        if part.get("type") == "text" and isinstance(part.get("text"), str):
            text_parts.append(str(part["text"]))
    return "\n".join(text_parts)


def _tool_name(message: NormalizedMessage) -> str:
    if message.tool_calls:
        first = message.tool_calls[0]
        function = first.get("function")
        if isinstance(function, dict) and isinstance(function.get("name"), str):
            return str(function["name"])
    return "tool"


def _tool_arguments(value: object) -> dict[str, object]:
    if isinstance(value, dict):
        return value
    if not isinstance(value, str) or not value.strip():
        return {}
    decoded = json.loads(value)
    return decoded if isinstance(decoded, dict) else {}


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
