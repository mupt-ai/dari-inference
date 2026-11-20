"""Hosted storage for the router's lease store.

The router keeps committed leases, prefetched lease successors, session pins,
and speculative previous decisions under opaque keys it owns. Values past
their expiry are ignored on read and removed by prune.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from agent_host.db import LinkGrant, ModelRouter, RoutingLease
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from .errors import OrganizationNotFoundError


@dataclass(frozen=True, slots=True)
class RoutingLeaseValue:
    model: str
    reasoning_effort: str
    start_turn: int
    turns_remaining: int
    expires_at: datetime


async def lookup_routing_lease(
    session: AsyncSession,
    *,
    router_id: str,
    lease_key: str,
) -> RoutingLeaseValue | None:
    record = await session.scalar(
        select(RoutingLease).where(
            RoutingLease.router_id == router_id,
            RoutingLease.lease_key == lease_key,
            RoutingLease.expires_at > datetime.now(tz=UTC),
        )
    )
    if record is None:
        return None
    # SQLite drops the timezone; values are always written in UTC.
    expires_at = record.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    return RoutingLeaseValue(
        model=record.model,
        reasoning_effort=record.reasoning_effort,
        start_turn=record.start_turn,
        turns_remaining=record.turns_remaining,
        expires_at=expires_at,
    )


async def upsert_routing_lease(
    session: AsyncSession,
    *,
    router_id: str,
    lease_key: str,
    value: RoutingLeaseValue,
) -> None:
    # A Dari Link grant keeps its leases under its own id.
    if (
        await session.get(ModelRouter, router_id) is None
        and await session.get(LinkGrant, router_id) is None
    ):
        raise OrganizationNotFoundError(f"Unknown router {router_id!r}.")
    now = datetime.now(tz=UTC)
    columns = {
        "model": value.model,
        "reasoning_effort": value.reasoning_effort,
        "start_turn": value.start_turn,
        "turns_remaining": value.turns_remaining,
        "expires_at": value.expires_at,
        "updated_at": now,
    }
    await session.execute(
        _lease_insert(session)
        .values(router_id=router_id, lease_key=lease_key, **columns)
        .on_conflict_do_update(
            index_elements=[RoutingLease.router_id, RoutingLease.lease_key],
            set_=columns,
        )
    )
    await session.commit()


async def delete_routing_lease(
    session: AsyncSession,
    *,
    router_id: str,
    lease_key: str,
) -> None:
    await session.execute(
        delete(RoutingLease).where(
            RoutingLease.router_id == router_id,
            RoutingLease.lease_key == lease_key,
        )
    )
    await session.commit()


async def prune_routing_leases(session: AsyncSession, *, router_id: str) -> int:
    result = await session.execute(
        delete(RoutingLease)
        .where(
            RoutingLease.router_id == router_id,
            RoutingLease.expires_at <= datetime.now(tz=UTC),
        )
        .execution_options(synchronize_session=False)
    )
    await session.commit()
    return result.rowcount or 0


def _lease_insert(session: AsyncSession):
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        return postgresql_insert(RoutingLease)
    if dialect == "sqlite":
        return sqlite_insert(RoutingLease)
    raise RuntimeError(f"Unsupported database dialect {dialect!r}.")
