"""Read-side aggregation of `cost_events` rows for dashboards + APIs."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.db import (
    COST_EVENT_KIND_E2B_SANDBOX_RUNTIME,
    COST_EVENT_KIND_OPENROUTER_LLM_CALL,
    CostEventAggregateRow,
    aggregate_cost_events_by_scope,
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

    The SQL ``SUM`` / ``COUNT`` lives in `db.repositories`; this service is
    purely orchestration: access check, fan out to the repository, fold the
    rows into the API-shaped `CostSummary`.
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
        rows = await aggregate_cost_events_by_scope(
            session,
            scope="organization",
            scope_id=organization_id,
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
        rows = await aggregate_cost_events_by_scope(
            session,
            scope="agent",
            scope_id=agent_id,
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
        rows = await aggregate_cost_events_by_scope(
            session,
            scope="session",
            scope_id=session_id,
        )
        return _build_summary("session", session_id, rows)


def _build_summary(
    scope_kind: CostScopeKind,
    scope_id: str,
    rows: list[CostEventAggregateRow],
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
        if row.event_kind == COST_EVENT_KIND_OPENROUTER_LLM_CALL:
            llm = LlmCostBreakdown(
                event_count=llm.event_count + row.count,
                total_cost_usd=llm.total_cost_usd + row.total_cost_usd,
                input_tokens=llm.input_tokens + row.input_tokens,
                cached_input_tokens=(llm.cached_input_tokens + row.cached_input_tokens),
                reasoning_tokens=llm.reasoning_tokens + row.reasoning_tokens,
                output_tokens=llm.output_tokens + row.output_tokens,
            )
        elif row.event_kind == COST_EVENT_KIND_E2B_SANDBOX_RUNTIME:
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
