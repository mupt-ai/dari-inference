"""Public request-field policy for OpenAI-compatible ingress."""

from __future__ import annotations

import json

from app.core.errors import UnsupportedRequestFieldError
from app.schemas.openai_chat import ChatCompletionRequest, ChatMessage

DEFERRED_CHAT_COMPLETION_FIELDS = {
    "frequency_penalty": "Deferred until pi-ai adds normalized frequency penalty support.",
    "logit_bias": "Provider-specific token IDs are not normalized by the MVP.",
    "logprobs": "Pi-AI does not normalize token logprobs today.",
    "n": "The router currently returns exactly one assistant message.",
    "parallel_tool_calls": "Deferred until provider stream compatibility is tested.",
    "presence_penalty": "Provider-specific penalty behavior is not normalized by the MVP.",
    "response_format": "Deferred until pi-ai adds structured-output support.",
    "seed": "Provider-dependent determinism is not exposed in the MVP.",
    "stop": "Deferred until pi-ai adds normalized stop-sequence support.",
    "tool_choice": "Tool-choice policy is not wired yet.",
    "tools": "Tool definitions are not wired through OpenAI-compatible ingress yet.",
    "top_logprobs": "Pi-AI does not normalize token logprobs today.",
    "top_p": "Deferred until pi-ai adds normalized top-p support.",
}


def validate_chat_completion_fields(payload: ChatCompletionRequest) -> None:
    """Reject unsupported fields explicitly instead of silently ignoring them."""
    extra_fields = sorted(payload.model_extra)
    for field in extra_fields:
        reason = DEFERRED_CHAT_COMPLETION_FIELDS.get(field)
        if reason is not None:
            msg = (
                f"`{field}` is not supported by the current Dari routing MVP. {reason}"
            )
            raise UnsupportedRequestFieldError(field, msg)

        msg = f"`{field}` is not a supported chat completion field."
        raise UnsupportedRequestFieldError(field, msg)

    for message_index, message in enumerate(payload.messages):
        _validate_message_content(message, message_index)
        _validate_message_tool_history(message, message_index)


def _validate_message_content(message: ChatMessage, message_index: int) -> None:
    content = message.content
    content_param = f"messages[{message_index}].content"
    if content is None:
        if message.role == "assistant" and message.tool_calls:
            return
        raise UnsupportedRequestFieldError(
            content_param,
            f"`{content_param}` must be a string or content part array.",
            code="invalid_message_content",
        )
    if isinstance(content, str):
        return

    for part_index, part in enumerate(content):
        _validate_content_part(message, part, f"{content_param}[{part_index}]")


def _validate_message_tool_history(
    message: ChatMessage,
    message_index: int,
) -> None:
    if message.role == "tool":
        if not message.tool_call_id:
            raise UnsupportedRequestFieldError(
                f"messages[{message_index}].tool_call_id",
                f"`messages[{message_index}].tool_call_id` is required for tool messages.",
                code="invalid_message_content",
            )
        return

    if message.tool_call_id is not None:
        raise UnsupportedRequestFieldError(
            f"messages[{message_index}].tool_call_id",
            f"`messages[{message_index}].tool_call_id` is only valid for tool messages.",
            code="invalid_message_content",
        )

    if not message.tool_calls:
        return
    if message.role != "assistant":
        raise UnsupportedRequestFieldError(
            f"messages[{message_index}].tool_calls",
            f"`messages[{message_index}].tool_calls` is only valid for assistant messages.",
            code="invalid_message_content",
        )

    for tool_call_index, tool_call in enumerate(message.tool_calls):
        _validate_tool_call(
            tool_call,
            f"messages[{message_index}].tool_calls[{tool_call_index}]",
        )


def _validate_tool_call(tool_call: dict[str, object], param: str) -> None:
    if not set(tool_call) <= {"id", "type", "function"}:
        raise UnsupportedRequestFieldError(
            param,
            f"`{param}` may only contain `id`, `type`, and `function`.",
            code="invalid_message_content",
        )
    tool_call_id = tool_call.get("id")
    if tool_call_id is not None and not isinstance(tool_call_id, str):
        raise UnsupportedRequestFieldError(
            f"{param}.id",
            f"`{param}.id` must be a string.",
            code="invalid_message_content",
        )
    tool_call_type = tool_call.get("type")
    if tool_call_type is not None and tool_call_type != "function":
        raise UnsupportedRequestFieldError(
            f"{param}.type",
            f"`{param}.type` must be `function`.",
            code="invalid_message_content",
        )

    function = tool_call.get("function")
    if not isinstance(function, dict):
        raise UnsupportedRequestFieldError(
            f"{param}.function",
            f"`{param}.function` must be an object.",
            code="invalid_message_content",
        )
    if not set(function) <= {"name", "arguments"}:
        raise UnsupportedRequestFieldError(
            f"{param}.function",
            f"`{param}.function` may only contain `name` and `arguments`.",
            code="invalid_message_content",
        )

    name = function.get("name")
    if not isinstance(name, str) or not name:
        raise UnsupportedRequestFieldError(
            f"{param}.function.name",
            f"`{param}.function.name` must be a non-empty string.",
            code="invalid_message_content",
        )

    arguments = function.get("arguments")
    if isinstance(arguments, dict):
        return
    if not isinstance(arguments, str):
        raise UnsupportedRequestFieldError(
            f"{param}.function.arguments",
            f"`{param}.function.arguments` must be a JSON object string.",
            code="invalid_message_content",
        )
    try:
        decoded = json.loads(arguments)
    except json.JSONDecodeError as exc:
        raise UnsupportedRequestFieldError(
            f"{param}.function.arguments",
            f"`{param}.function.arguments` must be valid JSON.",
            code="invalid_message_content",
        ) from exc
    if not isinstance(decoded, dict):
        raise UnsupportedRequestFieldError(
            f"{param}.function.arguments",
            f"`{param}.function.arguments` must decode to a JSON object.",
            code="invalid_message_content",
        )


def _validate_content_part(
    message: ChatMessage,
    part: dict[str, object],
    param: str,
) -> None:
    part_type = part.get("type")
    if part_type == "text":
        _validate_text_part(part, param)
        return
    if part_type == "image_url":
        _validate_image_part(message, part, param)
        return

    raise UnsupportedRequestFieldError(
        f"{param}.type",
        f"`{part_type}` content parts are not supported by the current Dari routing MVP.",
        code="unsupported_content_type",
    )


def _validate_text_part(part: dict[str, object], param: str) -> None:
    if not isinstance(part.get("text"), str):
        raise UnsupportedRequestFieldError(
            f"{param}.text",
            f"`{param}.text` must be a string.",
            code="invalid_message_content",
        )
    if set(part) != {"type", "text"}:
        raise UnsupportedRequestFieldError(
            param,
            f"`{param}` text parts may only contain `type` and `text`.",
            code="invalid_message_content",
        )


def _validate_image_part(
    message: ChatMessage,
    part: dict[str, object],
    param: str,
) -> None:
    if message.role not in {"user", "tool"}:
        raise UnsupportedRequestFieldError(
            f"{param}.type",
            "`image_url` content parts are supported only for user and tool messages.",
            code="unsupported_content_type",
        )
    if set(part) != {"type", "image_url"}:
        raise UnsupportedRequestFieldError(
            param,
            f"`{param}` image parts may only contain `type` and `image_url`.",
            code="invalid_message_content",
        )

    image_url = part.get("image_url")
    if not isinstance(image_url, dict):
        raise UnsupportedRequestFieldError(
            f"{param}.image_url",
            f"`{param}.image_url` must be an object.",
            code="invalid_message_content",
        )
    if set(image_url) != {"url"}:
        raise UnsupportedRequestFieldError(
            f"{param}.image_url",
            f"`{param}.image_url` may only contain `url`.",
            code="invalid_message_content",
        )

    url = image_url.get("url")
    if not isinstance(url, str):
        raise UnsupportedRequestFieldError(
            f"{param}.image_url.url",
            f"`{param}.image_url.url` must be a string.",
            code="invalid_message_content",
        )
    if url.startswith(("http://", "https://")):
        raise UnsupportedRequestFieldError(
            f"{param}.image_url.url",
            "Remote image URLs are not supported yet. Use a base64 data URL.",
            code="unsupported_remote_image_url",
        )
    if not _is_supported_image_data_url(url):
        raise UnsupportedRequestFieldError(
            f"{param}.image_url.url",
            f"`{param}.image_url.url` must be a data:image/...;base64 URL.",
            code="invalid_message_content",
        )


def _is_supported_image_data_url(url: str) -> bool:
    header, separator, data = url.partition(",")
    if separator != "," or not data:
        return False
    return header.startswith("data:image/") and header.endswith(";base64")
