"""String normalization helpers for boundary payloads."""

from __future__ import annotations

import unicodedata


_BIDI_CONTROL_CHARACTERS = frozenset(
    "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
)


def normalize_required_string(value: object, *, label: str, max_chars: int) -> str:
    """Return a stripped non-empty string within the configured character limit."""
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a string.")
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{label} must be non-empty.")
    if len(normalized) > max_chars:
        raise ValueError(f"{label} must be at most {max_chars} characters.")
    return normalized


def clip_optional_string(value: str | None, *, max_chars: int) -> str | None:
    """Return a stripped optional string silently truncated to the limit.

    For never-reject boundaries (telemetry, logs) where an oversized value
    should be clipped, not refused; use ``normalize_optional_string`` when
    overflow is a caller error.
    """
    if value is None:
        return None
    normalized = value.strip()
    if not normalized:
        return None
    return normalized[:max_chars]


def clip_optional_display_string(value: str | None, *, max_chars: int) -> str | None:
    """Normalize untrusted display text without rejecting telemetry ingest."""
    if max_chars < 1:
        raise ValueError("max_chars must be at least 1.")
    if value is None:
        return None
    normalized = unicodedata.normalize("NFC", value)
    normalized = "".join(
        " " if unicodedata.category(character) == "Cc" else character
        for character in normalized
        if character not in _BIDI_CONTROL_CHARACTERS
    )
    normalized = " ".join(normalized.split())
    if not normalized:
        return None
    if len(normalized) <= max_chars:
        return normalized
    return normalized[: max_chars - 1].rstrip() + "…"


def normalize_optional_string(
    value: object, *, label: str, max_chars: int
) -> str | None:
    """Return a stripped optional string within the configured character limit."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a string.")
    normalized = value.strip()
    if not normalized:
        return None
    if len(normalized) > max_chars:
        raise ValueError(f"{label} must be at most {max_chars} characters.")
    return normalized
