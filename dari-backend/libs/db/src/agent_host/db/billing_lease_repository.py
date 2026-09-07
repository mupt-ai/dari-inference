"""Serialized organization-concurrency lease operations."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.domain import (
    RoutingBillingAdmissionDenialCode,
    RoutingBillingAdmissionFacts,
    effective_billing_concurrency_limit,
    routing_billing_admission_denial,
)

from .billing_models import OrganizationBillingState, RoutingRequestLease
from .billing_repository_support import (
    BillingRecordConflictError,
    database_now,
    database_wall_clock_now,
    insert_do_nothing,
    normalized_datetime,
)
from .billing_state_repository import lock_organization_billing_state

type RoutingLeaseDenialReason = RoutingBillingAdmissionDenialCode


@dataclass(frozen=True, slots=True)
class AcquiredRoutingLease:
    outcome: Literal["acquired", "reused"]
    active_count: int
    effective_limit: int
    acquired_at: datetime
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class DeniedRoutingAdmission:
    outcome: Literal["denied"]
    denial_reason: RoutingLeaseDenialReason


type RoutingLeaseAcquireResult = AcquiredRoutingLease | DeniedRoutingAdmission


async def acquire_routing_request_lease(
    session: AsyncSession,
    *,
    organization_id: str,
    request_id: str,
    lease_duration: timedelta,
    counts_toward_concurrency: bool = True,
) -> RoutingLeaseAcquireResult:
    """Serialize admission and acquire one counting or drain-only lease."""
    if lease_duration <= timedelta(0):
        raise ValueError("lease_duration must be positive.")
    if not isinstance(counts_toward_concurrency, bool):
        raise ValueError("counts_toward_concurrency must be a boolean.")

    state = await lock_organization_billing_state(
        session, organization_id=organization_id
    )
    limit = _effective_concurrency_limit(state)
    existing = await session.scalar(
        select(RoutingRequestLease)
        .where(RoutingRequestLease.request_id == request_id)
        .with_for_update()
    )
    now = await database_wall_clock_now(session)
    if existing is not None:
        if existing.organization_id != organization_id:
            raise BillingRecordConflictError(
                "Routing request ID is leased by another organization."
            )
        if existing.counts_toward_concurrency is not counts_toward_concurrency:
            raise BillingRecordConflictError(
                "Routing request ID cannot change its concurrency accounting."
            )
    if existing is not None and normalized_datetime(existing.expires_at) > now:
        expires_at = normalized_datetime(existing.expires_at)
        return AcquiredRoutingLease(
            outcome="reused",
            active_count=await _active_lease_count(
                session, organization_id=organization_id, now=now
            ),
            effective_limit=limit,
            acquired_at=expires_at - lease_duration,
            expires_at=expires_at,
        )

    denial = routing_billing_admission_denial(_admission_facts(state), now=now)
    if denial is not None:
        return DeniedRoutingAdmission(outcome="denied", denial_reason=denial)

    active_count = await _active_lease_count(
        session, organization_id=organization_id, now=now
    )
    if counts_toward_concurrency and active_count >= limit:
        return DeniedRoutingAdmission(
            outcome="denied", denial_reason="concurrency_limited"
        )

    expires_at = now + lease_duration
    created = False
    if existing is not None:
        existing.expires_at = expires_at
        created = True
    else:
        created = await insert_do_nothing(
            session,
            RoutingRequestLease(
                request_id=request_id,
                organization_id=organization_id,
                expires_at=expires_at,
                counts_toward_concurrency=counts_toward_concurrency,
            ),
        )
        if not created:
            winner = await session.get(
                RoutingRequestLease, request_id, populate_existing=True
            )
            if winner is None or winner.organization_id != organization_id:
                raise BillingRecordConflictError(
                    "Routing request ID was concurrently leased by another organization."
                )
            if winner.counts_toward_concurrency is not counts_toward_concurrency:
                raise BillingRecordConflictError(
                    "Routing request ID changed concurrency accounting concurrently."
                )
            expires_at = normalized_datetime(winner.expires_at)

    return AcquiredRoutingLease(
        outcome="acquired" if created else "reused",
        active_count=active_count + (1 if created and counts_toward_concurrency else 0),
        effective_limit=limit,
        acquired_at=now if created else expires_at - lease_duration,
        expires_at=expires_at,
    )


async def release_routing_request_lease(
    session: AsyncSession,
    *,
    organization_id: str,
    request_id: str,
) -> bool:
    await lock_organization_billing_state(session, organization_id=organization_id)
    result = await session.execute(
        delete(RoutingRequestLease).where(
            RoutingRequestLease.request_id == request_id,
            RoutingRequestLease.organization_id == organization_id,
        )
    )
    return bool(result.rowcount)


async def reap_expired_routing_request_leases(
    session: AsyncSession,
    *,
    limit: int,
) -> int:
    if limit <= 0:
        raise ValueError("limit must be positive.")
    now = await database_now(session)
    expired = (
        select(RoutingRequestLease.request_id)
        .where(RoutingRequestLease.expires_at <= now)
        .order_by(RoutingRequestLease.expires_at, RoutingRequestLease.request_id)
        .limit(limit)
    )
    result = await session.execute(
        delete(RoutingRequestLease).where(
            RoutingRequestLease.request_id.in_(expired),
            RoutingRequestLease.expires_at <= now,
        )
    )
    return int(result.rowcount or 0)


async def _active_lease_count(
    session: AsyncSession,
    *,
    organization_id: str,
    now: datetime,
) -> int:
    count = await session.scalar(
        select(func.count())
        .select_from(RoutingRequestLease)
        .where(
            RoutingRequestLease.organization_id == organization_id,
            RoutingRequestLease.counts_toward_concurrency.is_(True),
            RoutingRequestLease.expires_at > now,
        )
    )
    return int(count or 0)


def _effective_concurrency_limit(state: OrganizationBillingState) -> int:
    return effective_billing_concurrency_limit(
        override=state.concurrency_limit_override,
        has_successful_payment=state.last_successful_payment_at is not None,
        auto_reload_requested=state.auto_reload_requested,
        auto_reload_operational_status=state.auto_reload_operational_status,
        risk_block_reason=state.risk_block_reason,
    )


def _admission_facts(state: OrganizationBillingState) -> RoutingBillingAdmissionFacts:
    def normalized(value: datetime | None) -> datetime | None:
        return normalized_datetime(value) if value is not None else None

    return RoutingBillingAdmissionFacts(
        risk_block_reason=state.risk_block_reason,
        setup_status=state.setup_status,
        last_local_increment_at=normalized(state.last_local_increment_at),
        balance_observed_at=normalized(state.metronome_balance_observed_at),
        next_known_expiry_at=normalized(state.next_known_expiry_at),
        projected_spendable_balance_usd=state.projected_spendable_balance_usd,
    )
