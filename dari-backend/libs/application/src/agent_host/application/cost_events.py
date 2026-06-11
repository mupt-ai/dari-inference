"""Read-side aggregation of `cost_events` rows for dashboards + APIs."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.db import (
    COST_EVENT_KIND_E2B_SANDBOX_RUNTIME,
    COST_EVENT_KIND_LLM_CALL,
    CostEventAggregateRow,
    Organization,
    OrganizationBillingSubscription,
    aggregate_cost_events_by_scope,
    lookup_agent_for_principal,
    lookup_session_for_principal,
    summarize_active_credit_grants,
)

from .constants import PRO_BILLING_SUBSCRIPTION_STATUSES
from .errors import (
    AgentAccessError,
    AgentNotFoundError,
    OrganizationAccessError,
    OrganizationCreditExhaustedError,
    OrganizationNotFoundError,
    SessionAccessError,
    SessionNotFoundError,
)


CostScopeKind = Literal["organization", "agent", "session"]
BillingPlan = Literal["free", "pro"]


@dataclass(frozen=True, slots=True)
class LlmCostBreakdown:
    """LLM call spend rolled up for one scope."""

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
    credit_granted_usd: Decimal | None = None
    credit_used_usd: Decimal | None = None
    credit_remaining_usd: Decimal | None = None
    credit_exhausted: bool | None = None
    next_credit_expiration_at: datetime | None = None
    billing_plan: BillingPlan | None = None
    billing_subscription_cancel_at_period_end: bool | None = None
    billing_subscription_current_period_end: datetime | None = None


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
        lock_for_update: bool = False,
        include_billing_state: bool = True,
    ) -> CostSummary:
        if organization_id != principal_id:
            raise OrganizationAccessError(
                f"Organization {organization_id!r} is not accessible "
                f"to principal {principal_id!r}."
            )
        await _require_organization(
            session,
            organization_id=organization_id,
            lock_for_update=lock_for_update,
        )
        rows = await aggregate_cost_events_by_scope(
            session,
            scope="organization",
            scope_id=organization_id,
        )
        credit_rows = await aggregate_cost_events_by_scope(
            session,
            scope="organization",
            scope_id=organization_id,
            managed=True,
        )
        credit_used_usd = _build_summary(
            "organization",
            organization_id,
            credit_rows,
        ).total_cost_usd
        credit_grants = await summarize_active_credit_grants(
            session,
            organization_id=organization_id,
            now=datetime.now(tz=UTC),
        )
        return _build_summary(
            "organization",
            organization_id,
            rows,
            credit_granted_usd=credit_grants.total_granted_usd,
            credit_used_usd=credit_used_usd,
            next_credit_expiration_at=credit_grants.next_expiration_at,
            **(
                await _billing_state_for_organization(
                    session,
                    organization_id=organization_id,
                )
                if include_billing_state
                else {}
            ),
        )

    async def is_organization_credit_exhausted(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
    ) -> bool:
        """Whether managed spend has consumed all of the org's active credits."""
        summary = await self.get_organization_cost_summary(
            session,
            organization_id=organization_id,
            principal_id=organization_id,
            include_billing_state=False,
        )
        return summary.credit_exhausted is True

    async def ensure_organization_has_remaining_credit(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
    ) -> None:
        """Reject new work when an organization's credits are exhausted."""
        summary = await self.get_organization_cost_summary(
            session,
            organization_id=organization_id,
            principal_id=organization_id,
            lock_for_update=True,
            include_billing_state=False,
        )
        if summary.credit_exhausted:
            if summary.credit_granted_usd is None or summary.credit_used_usd is None:
                raise RuntimeError("Credit summary is missing credit totals.")
            if summary.credit_granted_usd == 0:
                message = (
                    "Organization credits are exhausted. "
                    "This organization has no active credits."
                )
            else:
                message = (
                    "Organization credits are exhausted. "
                    f"This organization has used ${summary.credit_used_usd:.2f} "
                    f"of its ${summary.credit_granted_usd:.2f} active credits."
                )
            raise OrganizationCreditExhaustedError(message)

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
    *,
    credit_granted_usd: Decimal | None = None,
    credit_used_usd: Decimal | None = None,
    next_credit_expiration_at: datetime | None = None,
    billing_plan: BillingPlan | None = None,
    billing_subscription_cancel_at_period_end: bool | None = None,
    billing_subscription_current_period_end: datetime | None = None,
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
        if row.event_kind == COST_EVENT_KIND_LLM_CALL:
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

    credit_remaining_usd: Decimal | None = None
    credit_exhausted: bool | None = None
    if credit_granted_usd is not None and credit_used_usd is not None:
        raw_remaining = credit_granted_usd - credit_used_usd
        credit_remaining_usd = max(raw_remaining, Decimal("0"))
        credit_exhausted = raw_remaining <= 0

    return CostSummary(
        scope_kind=scope_kind,
        scope_id=scope_id,
        total_cost_usd=total_cost,
        event_count=total_events,
        llm=llm,
        sandbox=sandbox,
        cost_by_provider=cost_by_provider,
        credit_granted_usd=credit_granted_usd,
        credit_used_usd=credit_used_usd,
        credit_remaining_usd=credit_remaining_usd,
        credit_exhausted=credit_exhausted,
        next_credit_expiration_at=next_credit_expiration_at,
        billing_plan=billing_plan,
        billing_subscription_cancel_at_period_end=billing_subscription_cancel_at_period_end,
        billing_subscription_current_period_end=billing_subscription_current_period_end,
    )


async def _billing_state_for_organization(
    session: AsyncSession,
    *,
    organization_id: str,
) -> dict[str, object]:
    subscription = await session.scalar(
        select(OrganizationBillingSubscription)
        .where(
            OrganizationBillingSubscription.organization_id == organization_id,
            OrganizationBillingSubscription.provider == "stripe",
            OrganizationBillingSubscription.status.in_(
                PRO_BILLING_SUBSCRIPTION_STATUSES
            ),
            OrganizationBillingSubscription.deleted_at.is_(None),
        )
        .order_by(OrganizationBillingSubscription.created_at.desc())
        .limit(1)
    )
    if subscription is not None:
        return {
            "billing_plan": "pro",
            "billing_subscription_cancel_at_period_end": subscription.cancel_at_period_end,
            "billing_subscription_current_period_end": subscription.current_period_end,
        }

    return {
        "billing_plan": "free",
        "billing_subscription_cancel_at_period_end": None,
        "billing_subscription_current_period_end": None,
    }


async def _require_organization(
    session: AsyncSession,
    *,
    organization_id: str,
    lock_for_update: bool,
) -> None:
    statement = select(Organization).where(
        Organization.id == organization_id,
        Organization.deleted_at.is_(None),
    )
    if lock_for_update:
        statement = statement.with_for_update()
    organization = (await session.execute(statement)).scalar_one_or_none()
    if organization is None:
        raise OrganizationNotFoundError(f"Unknown organization {organization_id!r}.")
