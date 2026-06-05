"""Request size limits for public routing API ingress."""

from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass
import json

from app.core.errors import RequestLimitError, UnsupportedRequestFieldError
from app.schemas.openai_chat import ChatCompletionRequest


MEBIBYTE = 1024 * 1024


@dataclass(frozen=True, slots=True)
class RequestLimitConfig:
    """Centralized request size caps for OpenAI-compatible ingress."""

    max_request_body_bytes: int = 16 * MEBIBYTE
    max_total_text_bytes: int = 1 * MEBIBYTE
    max_data_url_image_bytes: int = 5 * MEBIBYTE
    max_tools_bytes: int = 512 * 1024
    max_routing_bytes: int = 128 * 1024
    max_metadata_pairs: int = 16
    max_metadata_key_chars: int = 64
    max_metadata_value_chars: int = 512


DEFAULT_REQUEST_LIMITS = RequestLimitConfig()


def validate_chat_completion_request_limits(
    payload: ChatCompletionRequest,
    limits: RequestLimitConfig,
) -> None:
    """Reject chat completion payloads that exceed public ingress size caps."""
    _validate_metadata_limits(payload, limits)
    _validate_tools_limits(payload, limits)
    _validate_routing_limits(payload, limits)
    _validate_total_text_limits(payload, limits)
    _validate_data_url_image_limits(payload, limits)


def _validate_metadata_limits(
    payload: ChatCompletionRequest,
    limits: RequestLimitConfig,
) -> None:
    metadata = payload.metadata
    if metadata is None:
        return
    if len(metadata) > limits.max_metadata_pairs:
        raise RequestLimitError(
            "metadata",
            f"`metadata` may contain at most {limits.max_metadata_pairs} pairs.",
        )
    for key, value in metadata.items():
        if len(key) > limits.max_metadata_key_chars:
            raise RequestLimitError(
                f"metadata.{key}",
                (
                    "`metadata` keys may contain at most "
                    f"{limits.max_metadata_key_chars} characters."
                ),
            )
        if not isinstance(value, str):
            raise UnsupportedRequestFieldError(
                f"metadata.{key}",
                "`metadata` values must be strings.",
                code="invalid_request",
            )
        if len(value) > limits.max_metadata_value_chars:
            raise RequestLimitError(
                f"metadata.{key}",
                (
                    "`metadata` values may contain at most "
                    f"{limits.max_metadata_value_chars} characters."
                ),
            )


def _validate_tools_limits(
    payload: ChatCompletionRequest,
    limits: RequestLimitConfig,
) -> None:
    if payload.tools is None:
        return
    size = _json_size_bytes(payload.tools)
    if size > limits.max_tools_bytes:
        raise RequestLimitError(
            "tools",
            f"`tools` exceeds the maximum size of {limits.max_tools_bytes} bytes.",
        )


def _validate_routing_limits(
    payload: ChatCompletionRequest,
    limits: RequestLimitConfig,
) -> None:
    if payload.routing is None:
        return
    size = _json_size_bytes(payload.routing.model_dump())
    if size > limits.max_routing_bytes:
        raise RequestLimitError(
            "routing",
            f"`routing` exceeds the maximum size of {limits.max_routing_bytes} bytes.",
        )


def _validate_total_text_limits(
    payload: ChatCompletionRequest,
    limits: RequestLimitConfig,
) -> None:
    total = 0
    for message in payload.messages:
        content = message.content
        if isinstance(content, str):
            total += _utf8_size(content)
        elif isinstance(content, list):
            total += sum(
                _utf8_size(text)
                for part in content
                for text in [_text_part_content(part)]
                if text is not None
            )

        for tool_call in message.tool_calls or []:
            function = tool_call.get("function")
            if isinstance(function, dict):
                arguments = function.get("arguments")
                if isinstance(arguments, str):
                    total += _utf8_size(arguments)

    if total > limits.max_total_text_bytes:
        raise RequestLimitError(
            "messages",
            (
                "`messages` text content exceeds the maximum size of "
                f"{limits.max_total_text_bytes} bytes."
            ),
        )


def _validate_data_url_image_limits(
    payload: ChatCompletionRequest,
    limits: RequestLimitConfig,
) -> None:
    for message_index, message in enumerate(payload.messages):
        if not isinstance(message.content, list):
            continue
        for part_index, part in enumerate(message.content):
            if part.get("type") != "image_url":
                continue
            image_url = part.get("image_url")
            if not isinstance(image_url, dict):
                continue
            url = image_url.get("url")
            if not isinstance(url, str) or not _is_supported_image_data_url(url):
                continue
            _validate_data_url_image_size(
                url,
                f"messages[{message_index}].content[{part_index}].image_url.url",
                limits,
            )


def _validate_data_url_image_size(
    url: str,
    param: str,
    limits: RequestLimitConfig,
) -> None:
    _header, _separator, data = url.partition(",")
    if _decoded_base64_size(data) > limits.max_data_url_image_bytes:
        raise RequestLimitError(
            param,
            (
                "`image_url.url` decoded image data exceeds the maximum size of "
                f"{limits.max_data_url_image_bytes} bytes."
            ),
        )
    try:
        base64.b64decode(data, validate=True)
    except binascii.Error as exc:
        raise UnsupportedRequestFieldError(
            param,
            f"`{param}` must contain valid base64 image data.",
            code="invalid_message_content",
        ) from exc


def _decoded_base64_size(data: str) -> int:
    padding = len(data) - len(data.rstrip("="))
    return (len(data) * 3 // 4) - padding


def _is_supported_image_data_url(url: str) -> bool:
    header, separator, data = url.partition(",")
    if separator != "," or not data:
        return False
    return header.startswith("data:image/") and header.endswith(";base64")


def _json_size_bytes(value: object) -> int:
    encoded = json.dumps(value, separators=(",", ":"), sort_keys=True)
    return _utf8_size(encoded)


def _utf8_size(value: str) -> int:
    return len(value.encode("utf-8"))


def _text_part_content(part: dict[str, object]) -> str | None:
    if part.get("type") != "text":
        return None
    text = part.get("text")
    return text if isinstance(text, str) else None
