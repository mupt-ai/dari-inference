"""Numeric normalization helpers for boundary payloads."""

from __future__ import annotations

import math


def normalize_nonnegative_float(value: object, *, label: str) -> float:
    """Return a finite non-negative float, rejecting booleans."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a non-negative number.")
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise ValueError(f"{label} must be a non-negative number.")
    return number


def normalize_optional_nonnegative_float(
    value: object,
    *,
    label: str,
) -> float | None:
    """Return None for absent values, otherwise a finite non-negative float."""
    if value is None:
        return None
    return normalize_nonnegative_float(value, label=label)


def normalize_optional_positive_int(value: object, *, label: str) -> int | None:
    """Return None for absent values, otherwise a positive integer."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{label} must be a positive integer.")
    return value
