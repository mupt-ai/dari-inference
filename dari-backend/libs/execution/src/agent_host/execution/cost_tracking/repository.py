"""Persistence helper for `CostEvent` rows."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_host.db import CostEvent as CostEventRow
from agent_host.domain import generate_prefixed_id

from .events import CostEvent


class CostEventRepository:
    """Write `CostEvent` dataclasses into the `cost_events` table.

    Read-side dashboard / quota aggregation lives elsewhere; this repository
    only owns write-path persistence concerns such as idempotency checks.
    """

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        self._session_factory = session_factory

    async def record(self, event: CostEvent) -> str:
        """Persist one cost event and return its generated id.

        Commits in its own session, independent of any caller transaction:
        if the surrounding unit of work rolls back, the cost row stays.
        That's deliberate — we already paid the upstream vendor, so the
        billing record must survive even when the turn that triggered it
        fails afterwards.
        """
        event_id = generate_prefixed_id("cost")
        async with self._session_factory() as session:
            session.add(_row_for_event(event_id, event))
            await session.commit()
        return event_id

    async def record_once_by_provider_request_id(self, event: CostEvent) -> str:
        """Persist one event unless this provider request was already recorded.

        Returns the existing event id when a duplicate is found, otherwise the
        newly-created event id. Events without a provider request id are always
        inserted because there is no stable idempotency key.

        Dedupe is scoped to the billed organization so identical provider
        request ids from different organizations never suppress each other's
        bills. The partial unique index on (organization_id, event_kind,
        provider_request_id) makes the check race-safe: a concurrent duplicate
        insert fails with IntegrityError and resolves to the winning row
        instead of double-billing.
        """
        if event.provider_request_id is None:
            return await self.record(event)

        event_id = generate_prefixed_id("cost")
        async with self._session_factory() as session:
            existing_id = await _existing_event_id(session, event)
            if existing_id is not None:
                return existing_id
            session.add(_row_for_event(event_id, event))
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                existing_id = await _existing_event_id(session, event)
                if existing_id is None:
                    raise
                return existing_id
        return event_id


async def _existing_event_id(session: AsyncSession, event: CostEvent) -> str | None:
    result = await session.execute(
        select(CostEventRow.id).where(
            CostEventRow.organization_id == event.attribution.organization_id,
            CostEventRow.event_kind == event.kind.value,
            CostEventRow.provider_request_id == event.provider_request_id,
        )
    )
    return result.scalars().first()


def _row_for_event(event_id: str, event: CostEvent) -> CostEventRow:
    return CostEventRow(
        id=event_id,
        organization_id=event.attribution.organization_id,
        agent_id=event.attribution.agent_id,
        version_id=event.attribution.version_id,
        session_id=event.attribution.session_id,
        message_id=event.attribution.message_id,
        event_kind=event.kind.value,
        provider=event.provider.value,
        managed=event.managed,
        provider_request_id=event.provider_request_id,
        model=event.model,
        input_tokens=event.input_tokens,
        cached_input_tokens=event.cached_input_tokens,
        reasoning_tokens=event.reasoning_tokens,
        output_tokens=event.output_tokens,
        input_cost_usd=event.input_cost_usd,
        cached_input_cost_usd=event.cached_input_cost_usd,
        reasoning_cost_usd=event.reasoning_cost_usd,
        output_cost_usd=event.output_cost_usd,
        total_cost_usd=event.total_cost_usd,
        cpu_count=event.cpu_count,
        memory_mb=event.memory_mb,
        duration_ms=event.duration_ms,
        vcpu_cost_usd=event.vcpu_cost_usd,
        memory_cost_usd=event.memory_cost_usd,
        started_at=event.started_at,
        ended_at=event.ended_at,
        metadata_json=event.metadata_json or None,
    )
