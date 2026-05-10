"""Shared helpers for env-var-safe identifier validation."""

from __future__ import annotations

from collections.abc import Callable
import re

ENVIRONMENT_VARIABLE_NAME_PATTERN = re.compile(r"^[A-Z_][A-Z0-9_]*$")

type ErrorMessage = str | Callable[[object], str]


def normalize_environment_variable_name(
    value: object,
    *,
    non_string_error: ErrorMessage,
    invalid_error: ErrorMessage,
    empty_error: ErrorMessage | None = None,
) -> str:
    """Normalize one env-var-safe identifier with caller-specific errors."""
    if not isinstance(value, str):
        raise ValueError(_render_error(non_string_error, value))

    normalized = value.strip()
    if not normalized:
        raise ValueError(
            _render_error(invalid_error if empty_error is None else empty_error, value)
        )
    if not ENVIRONMENT_VARIABLE_NAME_PATTERN.fullmatch(normalized):
        raise ValueError(_render_error(invalid_error, value))
    return normalized


def _render_error(template: ErrorMessage, value: object) -> str:
    if callable(template):
        return template(value)
    return template
