"""Shared transactional and idempotency helpers for billing repositories."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Generic, TypeVar

from sqlalchemy import func, inspect, select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

RecordT = TypeVar("RecordT")


class BillingRepositoryError(RuntimeError):
    """Base class for deterministic local billing-state failures."""


class BillingRecordConflictError(BillingRepositoryError):
    """An idempotency key was reused for different immutable facts."""


class BillingNewFundingBlockedError(BillingRepositoryError):
    """A serialized claim found an organization-wide billing hold."""


class OrganizationBillingStateNotFoundError(BillingRepositoryError):
    """An operation attempted to lock a billing projection that does not exist."""


class BillingFundingReceiptNotFoundError(BillingRepositoryError):
    """A funding release referenced an unknown local receipt."""


class BillingFundingStateError(BillingRepositoryError):
    """A funding receipt cannot make the requested state transition."""


class BillingAdjustmentBalanceEffectPendingError(BillingFundingStateError):
    """Another adjustment owns the linked receipt's balance effect."""


@dataclass(frozen=True, slots=True)
class IdempotentRecordResult(Generic[RecordT]):
    record: RecordT
    created: bool


async def database_now(session: AsyncSession) -> datetime:
    """Read the transaction clock and normalize it to aware UTC."""
    return await _read_database_timestamp(
        session,
        expression=func.now(),
        clock_name="now()",
    )


async def database_wall_clock_now(session: AsyncSession) -> datetime:
    """Read actual wall time for a cutoff decision made after row locking.

    PostgreSQL ``now()`` is fixed at transaction start, so it can predate a
    long ``FOR UPDATE`` wait. Other supported dialects evaluate ``now()`` at
    statement time and do not expose PostgreSQL's ``clock_timestamp()``.
    """
    bind = session.get_bind()
    expression = (
        func.clock_timestamp() if bind.dialect.name == "postgresql" else func.now()
    )
    return await _read_database_timestamp(
        session,
        expression=expression,
        clock_name=(
            "clock_timestamp()" if bind.dialect.name == "postgresql" else "now()"
        ),
    )


async def _read_database_timestamp(
    session: AsyncSession,
    *,
    expression: Any,
    clock_name: str,
) -> datetime:
    value = await session.scalar(select(expression))
    if not isinstance(value, datetime):
        raise BillingRepositoryError(
            f"Database did not return a timestamp for {clock_name}."
        )
    return normalized_datetime(value)


async def insert_do_nothing(session: AsyncSession, record: Any) -> bool:
    """Insert a transient ORM record and report whether this call won."""
    require_transient(record)
    table = record.__table__
    values = assigned_column_values(record)
    bind = session.get_bind()
    if bind.dialect.name == "postgresql":
        statement = postgresql_insert(table).values(**values)
    elif bind.dialect.name == "sqlite":
        statement = sqlite_insert(table).values(**values)
    else:
        raise BillingRepositoryError(
            f"Unsupported billing repository dialect {bind.dialect.name!r}."
        )
    primary_key = tuple(table.primary_key.columns)
    result = await session.execute(
        statement.on_conflict_do_nothing().returning(*primary_key)
    )
    return result.first() is not None


def assigned_column_values(record: Any) -> dict[str, Any]:
    """Return explicitly assigned ORM column values without forcing defaults."""
    state = inspect(record)
    return {
        attribute.key: state.dict[attribute.key]
        for attribute in state.mapper.column_attrs
        if attribute.key in state.dict
    }


def require_transient(record: Any) -> None:
    """Protect insert-once semantics from caller autoflush."""
    if not inspect(record).transient:
        raise BillingRepositoryError(
            "Billing create records must be transient ORM instances; do not add or "
            "flush them before calling the repository."
        )


def require_aware_datetime(value: datetime, *, field: str) -> None:
    """Reject ambiguous public financial timestamps."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must include a timezone offset.")


def assert_fields_match(
    existing: Any,
    proposed: Any,
    *,
    fields: tuple[str, ...],
    record_name: str,
    only_supplied: bool = False,
) -> None:
    """Reject reuse of an idempotency identity for divergent immutable facts.

    With ``only_supplied`` a ``None`` proposed value is treated as "not supplied"
    and skipped, which is what a provisioning retry needs.
    """
    mismatched = [
        field
        for field in fields
        if not (only_supplied and getattr(proposed, field) is None)
        and not values_equal(getattr(existing, field), getattr(proposed, field))
    ]
    if mismatched:
        field_text = ", ".join(mismatched)
        raise BillingRecordConflictError(
            f"Idempotent {record_name} differs in immutable fields: {field_text}."
        )


def values_equal(left: Any, right: Any) -> bool:
    """Compare persisted money/timestamps independent of driver representation."""
    if isinstance(left, datetime) and isinstance(right, datetime):
        return normalized_datetime(left) == normalized_datetime(right)
    if isinstance(left, Decimal) or isinstance(right, Decimal):
        return Decimal(left) == Decimal(right)
    return left == right


def normalized_datetime(value: datetime) -> datetime:
    """Normalize SQLite-naive database timestamps to aware UTC."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
