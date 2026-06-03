"""Public request-field policy for OpenAI-compatible ingress."""

from __future__ import annotations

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
