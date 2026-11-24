"""String normalization helpers for boundary payloads."""

from __future__ import annotations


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
