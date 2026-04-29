"""Decimal coercion helpers shared by application services."""

from __future__ import annotations

from decimal import Decimal


def as_decimal(value: object | None, *, default: Decimal | None = None) -> Decimal:
    """Coerce common DB/API numeric values into a Decimal.

    SQLAlchemy can hand back Decimal already, while SQLite/test paths may hand
    back ints, floats, or strings. Keep the normalization in one place so the
    service code does not grow one-off copies.
    """
    if value is None:
        if default is None:
            raise ValueError("Cannot coerce None to Decimal without a default.")
        return default
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))
