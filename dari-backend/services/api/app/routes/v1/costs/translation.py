"""Translate application cost summaries into HTTP response bodies."""

from __future__ import annotations

from agent_host.application import CostSummary
from agent_host.contracts import (
    CostLlmTotalsBody,
    CostSandboxTotalsBody,
    CostSummaryResponseBody,
)


def build_cost_summary_response(summary: CostSummary) -> CostSummaryResponseBody:
    return CostSummaryResponseBody(
        scope_kind=summary.scope_kind,
        scope_id=summary.scope_id,
        event_count=summary.event_count,
        total_cost_usd=summary.total_cost_usd,
        llm=CostLlmTotalsBody(
            event_count=summary.llm.event_count,
            total_cost_usd=summary.llm.total_cost_usd,
            input_tokens=summary.llm.input_tokens,
            cached_input_tokens=summary.llm.cached_input_tokens,
            reasoning_tokens=summary.llm.reasoning_tokens,
            output_tokens=summary.llm.output_tokens,
        ),
        sandbox=CostSandboxTotalsBody(
            event_count=summary.sandbox.event_count,
            total_cost_usd=summary.sandbox.total_cost_usd,
            duration_ms=summary.sandbox.duration_ms,
        ),
        cost_by_provider=summary.cost_by_provider,
        credit_granted_usd=summary.credit_granted_usd,
        credit_used_usd=summary.credit_used_usd,
        credit_remaining_usd=summary.credit_remaining_usd,
        credit_exhausted=summary.credit_exhausted,
        next_credit_expiration_at=summary.next_credit_expiration_at,
        billing_plan=summary.billing_plan,
        billing_subscription_cancel_at_period_end=summary.billing_subscription_cancel_at_period_end,
        billing_subscription_current_period_end=summary.billing_subscription_current_period_end,
    )
