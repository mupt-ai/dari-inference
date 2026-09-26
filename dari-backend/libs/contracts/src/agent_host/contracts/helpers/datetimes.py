"""Datetime helpers shared by contract mappers and boundary payloads."""

from __future__ import annotations

from datetime import UTC, datetime


def normalize_utc(value: datetime | None) -> datetime | None:
    """Treat naive datetimes from persistence as UTC for contract payloads."""
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=UTC)
