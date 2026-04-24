"""Read-side aggregation of `cost_events` rows for dashboards + APIs."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.db import (
    CostEvent,
    lookup_agent_for_principal,
    lookup_session_for_principal,
)

from .errors import (
    AgentAccessError,
    AgentNotFoundError,
    OrganizationAccessError,
    SessionAccessError,
    SessionNotFoundError,
)


CostScopeKind = Literal["organization", "agent", "session"]


@dataclass(frozen=True, slots=True)
class LlmCostBreakdown:
    """OpenRouter / LLM spend rolled up for one scope."""

    event_count: int = 0
    total_cost_usd: Decimal = Decimal("0")
    input_tokens: int = 0
    cached_input_tokens: int = 0
    reasoning_tokens: int = 0
    output_tokens: int = 0


@dataclass(frozen=True, slots=True)
class SandboxCostBreakdown:
    """E2B sandbox runtime spend rolled up for one scope."""

    event_count: int = 0
    total_cost_usd: Decimal = Decimal("0")
    duration_ms: int = 0


@dataclass(frozen=True, slots=True)
class CostSummary:
    """Totals for one scope (organization, agent, session)."""

    scope_kind: CostScopeKind
    scope_id: str
    total_cost_usd: Decimal
    event_count: int
    llm: LlmCostBreakdown
    sandbox: SandboxCostBreakdown
    cost_by_provider: dict[str, Decimal] = field(default_factory=dict)


class CostEventService:
    """Aggregate `cost_events` for scope-gated principals.

    Aggregation happens in Postgres (``SUM`` + ``COUNT`` over indexed columns)
    so the API stays constant-memory regardless of how many events a session
    has accumulated.
    """

    async def get_organization_cost_summary(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
        principal_id: str,
    ) -> CostSummary:
        if organization_id != principal_id:
            raise OrganizationAccessError(
                f"Organization {organization_id!r} is not accessible "
                f"to principal {principal_id!r}."
            )
        rows = await self._aggregate(
            session,
            column=CostEvent.organization_id,
            value=organization_id,
        )
        return _build_summary("organization", organization_id, rows)

    async def get_agent_cost_summary(
        self,
        session: AsyncSession,
        *,
        agent_id: str,
        principal_id: str,
    ) -> CostSummary:
        lookup = await lookup_agent_for_principal(
            session,
            agent_id=agent_id,
            principal_id=principal_id,
        )
        if not lookup.exists:
            raise AgentNotFoundError(f"Unknown agent {agent_id!r}.")
        if lookup.record is None:
            raise AgentAccessError(
                f"Agent {agent_id!r} is not accessible to principal {principal_id!r}."
            )
        rows = await self._aggregate(
            session,
            column=CostEvent.agent_id,
            value=agent_id,
        )
        return _build_summary("agent", agent_id, rows)

    async def get_session_cost_summary(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        principal_id: str,
    ) -> CostSummary:
        lookup = await lookup_session_for_principal(
            session,
            session_id=session_id,
            principal_id=principal_id,
        )
        if not lookup.exists:
            raise SessionNotFoundError(f"Unknown session {session_id!r}.")
        if lookup.record is None:
            raise SessionAccessError(
                f"Session {session_id!r} is not accessible to principal "
                f"{principal_id!r}."
            )
        rows = await self._aggregate(
            session,
            column=CostEvent.session_id,
            value=session_id,
        )
        return _build_summary("session", session_id, rows)

    @staticmethod
    async def _aggregate(
        session: AsyncSession,
        *,
        column,  # type: ignore[no-untyped-def]
        value: str,
    ) -> list[_AggregatedRow]:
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
            .where(column == value)
            .group_by(CostEvent.event_kind, CostEvent.provider)
        )
        return [
            _AggregatedRow(
                event_kind=row[0],
                provider=row[1],
                count=int(row[2]),
                total_cost_usd=Decimal(row[3]),
                input_tokens=int(row[4]),
                cached_input_tokens=int(row[5]),
                reasoning_tokens=int(row[6]),
                output_tokens=int(row[7]),
                duration_ms=int(row[8]),
            )
            for row in result.all()
        ]


@dataclass(frozen=True, slots=True)
class _AggregatedRow:
    event_kind: str
    provider: str
    count: int
    total_cost_usd: Decimal
    input_tokens: int
    cached_input_tokens: int
    reasoning_tokens: int
    output_tokens: int
    duration_ms: int


def _build_summary(
    scope_kind: CostScopeKind,
    scope_id: str,
    rows: list[_AggregatedRow],
) -> CostSummary:
    llm = LlmCostBreakdown()
    sandbox = SandboxCostBreakdown()
    cost_by_provider: dict[str, Decimal] = {}
    total_cost = Decimal("0")
    total_events = 0

    for row in rows:
        total_cost += row.total_cost_usd
        total_events += row.count
        cost_by_provider[row.provider] = (
            cost_by_provider.get(row.provider, Decimal("0")) + row.total_cost_usd
        )
        if row.event_kind == "openrouter_llm_call":
            llm = LlmCostBreakdown(
                event_count=llm.event_count + row.count,
                total_cost_usd=llm.total_cost_usd + row.total_cost_usd,
                input_tokens=llm.input_tokens + row.input_tokens,
                cached_input_tokens=(llm.cached_input_tokens + row.cached_input_tokens),
                reasoning_tokens=llm.reasoning_tokens + row.reasoning_tokens,
                output_tokens=llm.output_tokens + row.output_tokens,
            )
        elif row.event_kind == "e2b_sandbox_runtime":
            sandbox = SandboxCostBreakdown(
                event_count=sandbox.event_count + row.count,
                total_cost_usd=sandbox.total_cost_usd + row.total_cost_usd,
                duration_ms=sandbox.duration_ms + row.duration_ms,
            )

    return CostSummary(
        scope_kind=scope_kind,
        scope_id=scope_id,
        total_cost_usd=total_cost,
        event_count=total_events,
        llm=llm,
        sandbox=sandbox,
        cost_by_provider=cost_by_provider,
    )
