"""Query helpers for shared application services."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Generic, Literal, TypeVar

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts.helpers.decimals import as_decimal

from .models import (
    CostEvent,
    OrganizationCreditGrant,
)


CostEventScope = Literal["organization"]

RecordT = TypeVar("RecordT")


@dataclass(frozen=True, slots=True)
class AccessLookup(Generic[RecordT]):
    """Distinguish between missing rows and inaccessible rows."""

    exists: bool
    record: RecordT | None


@dataclass(frozen=True, slots=True)
class CostEventAggregateRow:
    """One (event_kind, provider) tally for a single cost-event scope."""

    event_kind: str
    provider: str
    count: int
    total_cost_usd: Decimal
    input_tokens: int
    cached_input_tokens: int
    reasoning_tokens: int
    output_tokens: int
    duration_ms: int


@dataclass(frozen=True, slots=True)
class ActiveCreditGrantSummary:
    """Active credit grants for one organization."""

    total_granted_usd: Decimal
    next_expiration_at: datetime | None


async def summarize_active_credit_grants(
    session: AsyncSession,
    *,
    organization_id: str,
    now: datetime,
) -> ActiveCreditGrantSummary:
    """Sum active credit grants and return the next upcoming expiration."""
    active_filter = (OrganizationCreditGrant.expires_at.is_(None)) | (
        OrganizationCreditGrant.expires_at > now
    )
    result = await session.execute(
        select(
            func.coalesce(func.sum(OrganizationCreditGrant.amount_usd), 0),
            func.min(OrganizationCreditGrant.expires_at),
        ).where(
            OrganizationCreditGrant.organization_id == organization_id,
            OrganizationCreditGrant.deleted_at.is_(None),
            active_filter,
        )
    )
    total, next_expiration = result.one()
    return ActiveCreditGrantSummary(
        total_granted_usd=as_decimal(total),
        next_expiration_at=next_expiration,
    )


async def sum_managed_cost_usd(
    session: AsyncSession,
    *,
    organization_id: str,
) -> Decimal:
    """Total managed spend for one organization, the side drawn from credits."""
    result = await session.execute(
        select(func.coalesce(func.sum(CostEvent.total_cost_usd), 0)).where(
            CostEvent.organization_id == organization_id,
            # Plain `managed`, not `managed IS true`: Postgres only matches
            # the partial index predicate verbatim.
            CostEvent.managed,
        )
    )
    return as_decimal(result.scalar_one())


async def aggregate_cost_events_by_scope(
    session: AsyncSession,
    *,
    scope: CostEventScope,
    scope_id: str,
) -> list[CostEventAggregateRow]:
    """Sum cost-event metrics grouped by (event_kind, provider) for one scope."""
    column = _COST_EVENT_SCOPE_COLUMNS[scope]
    result = await session.execute(
        select(
            CostEvent.event_kind,
            CostEvent.provider,
            func.count(CostEvent.id),
            func.coalesce(func.sum(CostEvent.total_cost_usd), 0),
            func.coalesce(func.sum(CostEvent.input_tokens), 0),
            func.coalesce(func.sum(CostEvent.cached_input_tokens), 0),
            func.coalesce(func.sum(CostEvent.reasoning_tokens), 0),
            func.coalesce(func.sum(CostEvent.output_tokens), 0),
            func.coalesce(func.sum(CostEvent.duration_ms), 0),
        )
        .where(column == scope_id)
        .group_by(CostEvent.event_kind, CostEvent.provider)
    )
    return [
        CostEventAggregateRow(
            event_kind=row[0],
            provider=row[1],
            count=int(row[2]),
            total_cost_usd=as_decimal(row[3]),
            input_tokens=int(row[4]),
            cached_input_tokens=int(row[5]),
            reasoning_tokens=int(row[6]),
            output_tokens=int(row[7]),
            duration_ms=int(row[8]),
        )
        for row in result.all()
    ]


_COST_EVENT_SCOPE_COLUMNS = {
    "organization": CostEvent.organization_id,
}
