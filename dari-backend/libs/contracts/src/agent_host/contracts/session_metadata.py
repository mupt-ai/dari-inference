"""Validation helpers for public session metadata."""

from __future__ import annotations

import re

SESSION_METADATA_MAX_KEYS = 20
SESSION_METADATA_MAX_KEY_LENGTH = 64
SESSION_METADATA_MAX_VALUE_LENGTH = 512
SESSION_METADATA_KEY_PATTERN = re.compile(r"^[A-Za-z0-9_.:-]+$")


def validate_session_metadata(
    value: dict[str, str] | None,
) -> dict[str, str]:
    """Validate and normalize optional session metadata."""
    if value is None:
        return {}
    if len(value) > SESSION_METADATA_MAX_KEYS:
        raise ValueError(
            f"Session metadata may contain at most {SESSION_METADATA_MAX_KEYS} keys."
        )

    normalized: dict[str, str] = {}
    for key, metadata_value in value.items():
        if not isinstance(key, str) or key == "":
            raise ValueError("Session metadata keys must be non-empty strings.")
        if len(key) > SESSION_METADATA_MAX_KEY_LENGTH:
            raise ValueError(
                "Session metadata keys may be at most "
                f"{SESSION_METADATA_MAX_KEY_LENGTH} characters."
            )
        if not SESSION_METADATA_KEY_PATTERN.fullmatch(key):
            raise ValueError(
                "Session metadata keys may contain only letters, numbers, '.', '_', ':', or '-'."
            )
        if not isinstance(metadata_value, str):
            raise ValueError("Session metadata values must be strings.")
        if len(metadata_value) > SESSION_METADATA_MAX_VALUE_LENGTH:
            raise ValueError(
                "Session metadata values may be at most "
                f"{SESSION_METADATA_MAX_VALUE_LENGTH} characters."
            )
        normalized[key] = metadata_value
    return normalized
