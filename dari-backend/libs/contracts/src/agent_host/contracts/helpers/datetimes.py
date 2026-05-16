"""Datetime helpers shared by contract mappers and boundary payloads."""

from __future__ import annotations

from datetime import UTC, datetime


def normalize_utc(value: datetime | None) -> datetime | None:
    """Treat naive datetimes from persistence as UTC for contract payloads."""
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=UTC)


def parse_datetime(value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise RuntimeError(
            f"Expected ISO datetime provider cost field, got {value!r}."
        ) from exc
