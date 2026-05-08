"""HTTP transport schemas for cost-summary endpoints."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict


class CostLlmTotalsBody(BaseModel):
    """Aggregate LLM spend + tokens for one scope."""

    model_config = ConfigDict(extra="forbid")

    event_count: int
    total_cost_usd: Decimal
    input_tokens: int
    cached_input_tokens: int
    reasoning_tokens: int
    output_tokens: int


class CostSandboxTotalsBody(BaseModel):
    """Aggregate sandbox runtime spend for one scope."""

    model_config = ConfigDict(extra="forbid")

    event_count: int
    total_cost_usd: Decimal
    duration_ms: int


class CostSummaryResponseBody(BaseModel):
    """HTTP body for one scope-level cost summary."""

    model_config = ConfigDict(extra="forbid")

    scope_kind: Literal["organization", "agent", "session"]
    scope_id: str
    event_count: int
    total_cost_usd: Decimal
    llm: CostLlmTotalsBody
    sandbox: CostSandboxTotalsBody
    cost_by_provider: dict[str, Decimal]
    credit_granted_usd: Decimal | None = None
    credit_used_usd: Decimal | None = None
    credit_remaining_usd: Decimal | None = None
    credit_exhausted: bool | None = None
    next_credit_expiration_at: datetime | None = None
    billing_plan: Literal["free", "pro"] | None = None
    billing_subscription_cancel_at_period_end: bool | None = None
    billing_subscription_current_period_end: datetime | None = None
