"""Persistence helper for `CostEvent` rows."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_host.db import CostEvent as CostEventRow
from agent_host.domain import generate_prefixed_id

from .events import CostEvent


class CostEventRepository:
    """Write `CostEvent` dataclasses into the `cost_events` table.

    Reads do not live here — the downstream dashboard / quota readers will
    use plain SQL. A repository here would add premature coupling.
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
        row = CostEventRow(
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
        async with self._session_factory() as session:
            session.add(row)
            await session.commit()
        return event_id
