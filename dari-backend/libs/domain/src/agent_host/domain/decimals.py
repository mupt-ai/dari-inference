"""Decimal coercion helpers shared across Agent Host packages."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation


def as_decimal(value: object | None, *, default: Decimal | None = None) -> Decimal:
    """Coerce common DB/API numeric values into a Decimal.

    SQLAlchemy can hand back Decimal already, while SQLite/test paths and
    provider payloads may hand back ints, floats, or strings. Keep the
    normalization in one place so service code does not grow one-off copies.
    """
    if value is None:
        if default is None:
            raise ValueError("Cannot coerce None to Decimal without a default.")
        return default
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def optional_decimal(value: object | None) -> Decimal | None:
    """Coerce a provider payload numeric value into Decimal when possible."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return as_decimal(value)
    except (InvalidOperation, ValueError):
        return None


def decimal_to_string(value: Decimal | None) -> str | None:
    """Serialize an optional Decimal while preserving None."""
    if value is None:
        return None
    return str(value)
