"""Decimal coercion helpers for untyped boundary values."""

from __future__ import annotations

from decimal import Decimal


def as_decimal(value: object | None, *, default: Decimal | None = None) -> Decimal:
    """Coerce common DB/API/provider numeric values into a Decimal."""
    if value is None:
        if default is None:
            raise ValueError("Cannot coerce None to Decimal without a default.")
        return default
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))
