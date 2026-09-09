"""Routing billing policy stamps, canonical charges, and finalization."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Context, Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.observability import capture_exception
from agent_host.contracts import (
    RoutingBillingFinalizationPayload,
    RoutingRequestIngestPayload,
)
from agent_host.contracts.routing_billing_api import (
    RoutingBillingProviderAttemptPayload,
)
from agent_host.db import (
    COST_EVENT_KIND_ROUTER_FEE,
    CostEvent,
    BillingEventFinalizationResult,
    OrganizationBillingState,
    RoutingBillingEvent,
    billing_database_wall_clock_now,
    finalize_routing_billing_event,
)
from agent_host.domain import (
    BILLING_MONEY_SCALE,
    BILLING_POLICY_VERSION_LEGACY,
    BillingPolicyVersion,
    generate_prefixed_id,
)

MONEY_QUANTUM = Decimal(1).scaleb(-BILLING_MONEY_SCALE)
ROUTER_FEE_RATE = Decimal("0.10")
# One Auto Router selection. The caller runs the provider call itself, so there
# is no provider cost and no savings to share; Dari charges a flat fee.
AUTO_ROUTER_SELECTION_FEE_USD = Decimal("0.001")
_ZERO = Decimal(0).scaleb(-BILLING_MONEY_SCALE)
# Forty significant digits cover any amount the 20-digit ledger column can
# hold, with room for intermediate sums; anything larger is rejected.
_MONEY_CONTEXT = Context(prec=40, rounding=ROUND_HALF_UP)


@dataclass(frozen=True, slots=True)
class RoutingBillingAdmissionStamp:
    billing_policy_version: BillingPolicyVersion
    admitted_at: datetime


@dataclass(frozen=True, slots=True)
class RoutingChargeCalculation:
    provider_input_cost_usd: Decimal
    provider_cache_read_cost_usd: Decimal
    provider_cache_write_cost_usd: Decimal
    provider_output_cost_usd: Decimal
    provider_cost_usd: Decimal
    provider_pricing_known: bool
    billable_provider_cost_usd: Decimal
    benchmark_replay_cost_usd: Decimal
    raw_savings_usd: Decimal
    positive_savings_usd: Decimal
    router_fee_usd: Decimal
    customer_charge_usd: Decimal
    usage_estimated: bool


def quantize_routing_money(value: Decimal) -> Decimal:
    """Canonicalize one finite money amount to the database precision."""
    amount = Decimal(value)
    if not amount.is_finite():
        raise ValueError("Routing money must be finite.")
    try:
        return amount.quantize(MONEY_QUANTUM, context=_MONEY_CONTEXT)
    except InvalidOperation as exc:
        raise ValueError("Routing money is outside the supported range.") from exc


def calculate_routing_charge(
    payload: RoutingBillingFinalizationPayload,
) -> RoutingChargeCalculation:
    """Calculate the immutable V1 charge from authoritative terminal facts."""
    attempts = payload.provider_attempts
    costs = [_canonical_provider_costs(attempt) for attempt in attempts]
    input_cost, cache_read_cost, cache_write_cost, output_cost, provider_cost = (
        [quantize_routing_money(sum(column, _ZERO)) for column in zip(*costs)]
        if costs
        else [_ZERO] * 5
    )
    benchmark_cost = _canonical_benchmark_cost(payload)
    provider_pricing_complete = bool(attempts) and all(
        _attempt_cost_known(attempt) for attempt in attempts
    )
    raw_savings = (
        quantize_routing_money(benchmark_cost - provider_cost)
        if provider_pricing_complete and payload.benchmark_pricing_known
        else _ZERO
    )
    positive_savings = max(raw_savings, _ZERO)

    terminal_attempt = attempts[-1] if attempts else None
    # Completed and cancelled terminals both carry usage, exact or estimated
    # from what was delivered before the abort. The fee applies to either once
    # pricing is known; a failed terminal carries no billable work.
    terminal_has_usage = terminal_attempt is not None and (
        (
            payload.terminal_outcome == "completed"
            and terminal_attempt.outcome == "completed"
        )
        or (
            payload.terminal_outcome == "customer_canceled"
            and terminal_attempt.outcome == "customer_canceled"
        )
    )
    usage_estimated = any(attempt.usage_estimated for attempt in attempts)
    billable_provider_cost = quantize_routing_money(
        sum(
            (
                total
                for attempt, (*_, total) in zip(attempts, costs)
                if attempt.provider_key_source == "managed"
                and attempt.provider_pricing_known
            ),
            _ZERO,
        )
    )
    if payload.terminal_outcome == "selection":
        router_fee = quantize_routing_money(AUTO_ROUTER_SELECTION_FEE_USD)
    elif (
        terminal_has_usage
        and terminal_attempt is not None
        and terminal_attempt.provider_key_source in {"managed", "user"}
        and provider_pricing_complete
        and payload.benchmark_pricing_known
    ):
        router_fee = quantize_routing_money(positive_savings * ROUTER_FEE_RATE)
    else:
        router_fee = _ZERO
    customer_charge = quantize_routing_money(billable_provider_cost + router_fee)
    return RoutingChargeCalculation(
        provider_input_cost_usd=input_cost,
        provider_cache_read_cost_usd=cache_read_cost,
        provider_cache_write_cost_usd=cache_write_cost,
        provider_output_cost_usd=output_cost,
        provider_cost_usd=provider_cost,
        provider_pricing_known=provider_pricing_complete,
        billable_provider_cost_usd=billable_provider_cost,
        benchmark_replay_cost_usd=benchmark_cost,
        raw_savings_usd=raw_savings,
        positive_savings_usd=positive_savings,
        router_fee_usd=router_fee,
        customer_charge_usd=customer_charge,
        usage_estimated=usage_estimated,
    )


def legacy_router_fee_event(report: RoutingRequestIngestPayload) -> CostEvent | None:
    """Dari's savings fee for one legacy request, as a credit-consuming cost event.

    The routing report already carries the attempt facts and the benchmark
    replay cost, so the same calculator that prices savings requests prices
    the fee here. Savings admissions are charged by finalization instead, and
    a request with nothing to charge writes no row.
    """
    if (
        report.billing_policy_version != "legacy"
        or report.billing_terminal_outcome is None
        or report.billing_provider_attempts is None
        or report.admitted_at is None
    ):
        return None
    try:
        payload = RoutingBillingFinalizationPayload(
            request_id=report.request_id,
            organization_id=report.organization_id,
            billing_policy_version="legacy",
            event_schema_version=1,
            provider_attempts=report.billing_provider_attempts,
            benchmark_replay_cost_usd=(
                None
                if report.benchmark_replay_cost_usd is None
                else str(report.benchmark_replay_cost_usd)
            ),
            benchmark_pricing_known=report.benchmark_replay_cost_usd is not None,
            terminal_outcome=report.billing_terminal_outcome,
            admitted_at=report.admitted_at,
            finalized_at=report.completed_at or report.received_at,
        )
        charge = calculate_routing_charge(payload)
    except ValueError as exc:
        capture_exception(
            exc,
            operation="billing.legacy_router_fee_skipped",
            context={
                "request_id": report.request_id,
                "organization_id": report.organization_id,
            },
        )
        return None
    if charge.router_fee_usd <= 0:
        return None
    return CostEvent(
        id=generate_prefixed_id("cost"),
        organization_id=report.organization_id,
        event_kind=COST_EVENT_KIND_ROUTER_FEE,
        provider="dari",
        managed=True,
        provider_request_id=report.request_id,
        model=report.selected_model,
        total_cost_usd=charge.router_fee_usd,
        started_at=report.received_at,
        ended_at=report.completed_at,
        metadata_json={
            "source": "routing_api",
            "router_id": report.router_id,
            "request_id": report.request_id,
            "provider_key_source": report.provider_key_source,
            "provider_cost_usd": str(charge.provider_cost_usd),
            "benchmark_replay_cost_usd": str(charge.benchmark_replay_cost_usd),
            "positive_savings_usd": str(charge.positive_savings_usd),
            "usage_estimated": charge.usage_estimated,
        },
    )


class RoutingBillingService:
    """Own the deployment policy, admission stamps, and one finalization transaction."""

    def __init__(
        self,
        *,
        deployment_policy: BillingPolicyVersion,
    ) -> None:
        self._deployment_policy = deployment_policy

    async def stamp_admission(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
    ) -> RoutingBillingAdmissionStamp:
        admitted_at = await billing_database_wall_clock_now(session)
        state = await session.scalar(
            select(OrganizationBillingState)
            .where(OrganizationBillingState.organization_id == organization_id)
            .with_for_update()
        )
        return RoutingBillingAdmissionStamp(
            billing_policy_version=self._organization_policy_from_state(state),
            admitted_at=admitted_at,
        )

    async def organization_policy(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
    ) -> BillingPolicyVersion:
        """Resolve the deployment kill switch plus the organization's stamp."""
        state = await session.get(OrganizationBillingState, organization_id)
        return self._organization_policy_from_state(state)

    @property
    def deployment_policy(self) -> BillingPolicyVersion:
        """The policy this deployment stamps on activated organizations."""
        return self._deployment_policy

    def _organization_policy_from_state(
        self,
        state: OrganizationBillingState | None,
    ) -> BillingPolicyVersion:
        # Activation is per organization and happens once. After that, every
        # activated organization follows the deployment's policy version, so a
        # later version change needs no re-activation.
        if (
            self._deployment_policy != BILLING_POLICY_VERSION_LEGACY
            and state is not None
            and state.billing_policy_version != BILLING_POLICY_VERSION_LEGACY
        ):
            return self._deployment_policy
        return BILLING_POLICY_VERSION_LEGACY

    async def finalize(
        self,
        session: AsyncSession,
        payload: RoutingBillingFinalizationPayload,
    ) -> BillingEventFinalizationResult:
        charge = calculate_routing_charge(payload)
        # Legacy requests retain the old ledger and deliberately do not require
        # savings-billing state. Finalization always honors the admission stamp.
        if payload.billing_policy_version == BILLING_POLICY_VERSION_LEGACY:
            return BillingEventFinalizationResult(
                event=None,
                created=False,
                balance_charged=False,
                lease_released=False,
            )
        last_attempt = (
            payload.provider_attempts[-1] if payload.provider_attempts else None
        )
        attempts_json = [
            attempt.model_dump(mode="json") for attempt in payload.provider_attempts
        ]
        # The routing report is looked up under the organization lock inside
        # finalize_routing_billing_event, so a report landing at the same
        # moment is either seen here or links itself once this commits.
        event = RoutingBillingEvent(
            id=generate_prefixed_id("rbe"),
            organization_id=payload.organization_id,
            routing_request_id=None,
            request_id=payload.request_id,
            billing_policy_version=payload.billing_policy_version,
            event_schema_version=payload.event_schema_version,
            provider_attempts=attempts_json,
            provider=last_attempt.provider if last_attempt is not None else None,
            model=last_attempt.model if last_attempt is not None else None,
            provider_key_source=(
                last_attempt.provider_key_source if last_attempt is not None else None
            ),
            provider_request_id=(
                last_attempt.provider_request_id if last_attempt is not None else None
            ),
            provider_input_tokens=_sum_attempt_tokens(
                payload.provider_attempts, "provider_input_tokens"
            ),
            provider_cache_read_tokens=_sum_attempt_tokens(
                payload.provider_attempts, "provider_cache_read_tokens"
            ),
            provider_cache_write_tokens=_sum_attempt_tokens(
                payload.provider_attempts, "provider_cache_write_tokens"
            ),
            provider_output_tokens=_sum_attempt_tokens(
                payload.provider_attempts, "provider_output_tokens"
            ),
            provider_input_cost_usd=charge.provider_input_cost_usd,
            provider_cache_read_cost_usd=charge.provider_cache_read_cost_usd,
            provider_cache_write_cost_usd=charge.provider_cache_write_cost_usd,
            provider_output_cost_usd=charge.provider_output_cost_usd,
            provider_cost_usd=charge.provider_cost_usd,
            provider_pricing_known=charge.provider_pricing_known,
            billable_provider_cost_usd=charge.billable_provider_cost_usd,
            benchmark_replay_cost_usd=charge.benchmark_replay_cost_usd,
            benchmark_pricing_known=payload.benchmark_pricing_known,
            raw_savings_usd=charge.raw_savings_usd,
            positive_savings_usd=charge.positive_savings_usd,
            router_fee_usd=charge.router_fee_usd,
            customer_charge_usd=charge.customer_charge_usd,
            terminal_outcome=payload.terminal_outcome,
            admitted_at=payload.admitted_at,
            finalized_at=payload.finalized_at,
        )
        result = await finalize_routing_billing_event(session, event)
        await session.commit()
        return result


def _attempt_cost_known(attempt: RoutingBillingProviderAttemptPayload) -> bool:
    """Known pricing, or a failed attempt that produced no usage and so cost nothing.

    A retry that fails before the provider returns anything must not erase the
    savings of the attempt that then completed.
    """
    if attempt.provider_pricing_known:
        return True
    return attempt.outcome == "provider_failed" and not any(
        (
            attempt.provider_input_tokens,
            attempt.provider_cache_read_tokens,
            attempt.provider_cache_write_tokens,
            attempt.provider_output_tokens,
        )
    )


def _canonical_provider_costs(
    attempt: RoutingBillingProviderAttemptPayload,
) -> tuple[Decimal, ...]:
    """Return (input, cache read, cache write, output, total) for one attempt."""
    supplied = (
        attempt.provider_input_cost_usd,
        attempt.provider_cache_read_cost_usd,
        attempt.provider_cache_write_cost_usd,
        attempt.provider_output_cost_usd,
        attempt.provider_cost_usd,
    )
    if not attempt.provider_pricing_known:
        if any(value is not None for value in supplied):
            raise ValueError("Unknown provider pricing requires null costs.")
        return (_ZERO,) * 5
    if any(value is None for value in supplied):
        raise ValueError("Known provider pricing requires every cost component.")
    costs = tuple(
        quantize_routing_money(Decimal(value))
        for value in supplied
        if value is not None
    )
    if any(value < 0 for value in costs):
        raise ValueError("Provider costs must be non-negative.")
    if costs[4] != quantize_routing_money(sum(costs[:4], _ZERO)):
        raise ValueError("Provider total must equal its quantized component sum.")
    return costs


def _canonical_benchmark_cost(payload: RoutingBillingFinalizationPayload) -> Decimal:
    cost = (
        None
        if payload.benchmark_replay_cost_usd is None
        else Decimal(payload.benchmark_replay_cost_usd)
    )
    if not payload.benchmark_pricing_known:
        if cost is not None:
            raise ValueError("Unknown benchmark pricing requires a null cost.")
        return _ZERO
    if cost is None:
        raise ValueError("Known benchmark pricing requires a cost.")
    benchmark = quantize_routing_money(cost)
    if benchmark < 0:
        raise ValueError("Benchmark replay cost must be non-negative.")
    return benchmark


def _sum_attempt_tokens(
    attempts: list[RoutingBillingProviderAttemptPayload],
    field: Literal[
        "provider_input_tokens",
        "provider_cache_read_tokens",
        "provider_cache_write_tokens",
        "provider_output_tokens",
    ],
) -> int | None:
    values = [getattr(attempt, field) for attempt in attempts]
    known = [value for value in values if value is not None]
    return sum(known) if known else None
