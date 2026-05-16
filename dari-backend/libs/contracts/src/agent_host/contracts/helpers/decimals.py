"""Decimal coercion helpers for untyped boundary values."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation


def as_decimal(value: object | None, *, default: Decimal | None = None) -> Decimal:
    """Coerce common DB/API/provider numeric values into a Decimal."""
    if value is None:
        if default is None:
            raise ValueError("Cannot coerce None to Decimal without a default.")
        return default
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def optional_decimal(value: object | None) -> Decimal | None:
    """Coerce a numeric payload value into Decimal when possible."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return as_decimal(value)
    except (InvalidOperation, ValueError):
        return None
