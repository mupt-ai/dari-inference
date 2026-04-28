"""Defensive type-coercion helpers shared by the cost-tracking package.

Provider payloads (OpenRouter ``usage``, E2B sandbox metadata) come in as
loose ``dict[str, object]`` from JSON deserialization. These helpers narrow
each field to the type we want without raising on the off chance the
upstream shape drifts.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any


def as_decimal(value: object) -> Decimal | None:
    """Return ``value`` as a Decimal, or None if it can't safely round-trip."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, (int, float)):
        try:
            return Decimal(str(value))
        except InvalidOperation:
            return None
    if isinstance(value, str):
        try:
            return Decimal(value)
        except InvalidOperation:
            return None
    return None


def int_or_zero(value: object) -> int:
    """Return ``value`` as an int, or 0 if it isn't numeric."""
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    return 0


def dict_or_empty(value: object) -> dict[str, Any]:
    """Return ``value`` as a dict, or an empty dict if it isn't one."""
    return value if isinstance(value, dict) else {}


def non_empty_string(value: object) -> str | None:
    """Return ``value`` as a non-empty string, or None otherwise."""
    if isinstance(value, str) and value:
        return value
    return None
