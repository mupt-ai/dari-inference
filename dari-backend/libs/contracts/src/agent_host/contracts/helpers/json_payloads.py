"""JSON payload serialization and UTF-8 sizing helpers."""

from __future__ import annotations

import json


def utf8_size(value: str) -> int:
    """Return the UTF-8 byte length of a string."""
    return len(value.encode("utf-8"))


def truncate_utf8(value: str, max_bytes: int) -> tuple[str, int]:
    """Return a UTF-8-safe prefix and omitted byte count."""
    if max_bytes < 0:
        raise ValueError("max_bytes must be non-negative.")
    encoded = value.encode("utf-8")
    if len(encoded) <= max_bytes:
        return value, 0
    prefix = encoded[:max_bytes].decode("utf-8", errors="ignore")
    return prefix, len(encoded) - utf8_size(prefix)


def minified_json_dumps(value: object, *, sort_keys: bool = False) -> str:
    """Serialize a JSON-compatible value without whitespace for payload sizing."""
    return json.dumps(
        value,
        ensure_ascii=False,
        default=str,
        separators=(",", ":"),
        sort_keys=sort_keys,
    )
