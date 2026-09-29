"""JSON payload serialization and UTF-8 sizing helpers."""

from __future__ import annotations

import json


def utf8_size(value: str) -> int:
    """Return the UTF-8 byte length of a string."""
    return len(value.encode("utf-8"))


def minified_json_dumps(value: object, *, sort_keys: bool = False) -> str:
    """Serialize a JSON-compatible value without whitespace for payload sizing."""
    return json.dumps(
        value,
        ensure_ascii=False,
        default=str,
        separators=(",", ":"),
        sort_keys=sort_keys,
    )
