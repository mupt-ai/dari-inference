"""Bound runtime-emitted event payloads so they cross worker boundaries safely."""

from __future__ import annotations

from typing import Any

from .json_payloads import minified_json_dumps, truncate_utf8, utf8_size

_MAX_EVENT_FIELD_BYTES = 16 * 1024
_MAX_EVENT_PREVIEW_BYTES = 64 * 1024
_MAX_EVENT_PAYLOAD_BYTES = 128 * 1024
_MAX_EVENT_LIST_ITEMS = 100


def bound_event_data(data: dict[str, Any]) -> dict[str, Any]:
    """Keep one runtime-emitted event small enough to cross worker boundaries safely."""
    serialized = minified_json_dumps(data)
    original_bytes = utf8_size(serialized)
    if original_bytes <= _MAX_EVENT_PAYLOAD_BYTES:
        return data

    truncated = _truncate_event_value(data)
    if isinstance(truncated, dict):
        truncated_with_metadata = {
            **truncated,
            "_dariTruncated": True,
            "originalBytes": original_bytes,
        }
        if (
            utf8_size(minified_json_dumps(truncated_with_metadata))
            <= _MAX_EVENT_PAYLOAD_BYTES
        ):
            return truncated_with_metadata

    preview, omitted = truncate_utf8(serialized, _MAX_EVENT_PREVIEW_BYTES)
    return {
        "_dariTruncated": True,
        "originalBytes": original_bytes,
        "preview": preview,
        "omittedBytes": omitted,
    }


def _truncate_event_value(value: Any) -> Any:
    if isinstance(value, str):
        prefix, omitted = truncate_utf8(value, _MAX_EVENT_FIELD_BYTES)
        if omitted == 0:
            return value
        return (
            prefix
            + "\n\n[Event field truncated by Dari: "
            + f"{omitted} bytes omitted to keep worker payloads small.]"
        )
    if isinstance(value, list):
        truncated_items = [
            _truncate_event_value(item) for item in value[:_MAX_EVENT_LIST_ITEMS]
        ]
        omitted_items = len(value) - len(truncated_items)
        if omitted_items > 0:
            truncated_items.append(
                {"_dariTruncated": True, "omittedItems": omitted_items}
            )
        return truncated_items
    if isinstance(value, dict):
        return {key: _truncate_event_value(item) for key, item in value.items()}
    return value
