"""Facade that other execution modules call to record cost."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Protocol

from agent_host.contracts import PiProviderCost
from agent_host.domain.decimals import as_decimal, decimal_to_string

from ..sandboxes.e2b.constants import E2BPricing
from ..sandboxes.e2b.costs import compute_e2b_sandbox_cost
from ..llm.openrouter import extract_openrouter_cost
from .events import (
    CostAttribution,
    CostEvent,
    CostEventKind,
    CostEventProvider,
)
from .repository import CostEventRepository

logger = logging.getLogger(__name__)


class CostTracker(Protocol):
    """Record cost events for one LLM call or one sandbox lifecycle."""

    async def record_openrouter_llm_call(
        self,
        *,
        attribution: CostAttribution,
        response_json: dict[str, Any] | None,
        model_id: str | None,
        managed: bool,
        started_at: datetime | None = None,
        ended_at: datetime | None = None,
    ) -> str | None:
        """Record one OpenRouter call. Returns the event id, or None if skipped."""
        ...

    async def record_llm_call(
        self,
        *,
        attribution: CostAttribution,
        cost: PiProviderCost,
        started_at: datetime | None = None,
        ended_at: datetime | None = None,
    ) -> str | None:
        """Record one provider-side LLM call. Returns the event id, or None."""
        ...

    async def record_e2b_sandbox_runtime(
        self,
        *,
        attribution: CostAttribution,
        sandbox_id: str | None,
        cpu_count: int | None,
        memory_mb: int | None,
        started_at: datetime,
        ended_at: datetime,
        managed: bool,
        metadata_json: dict[str, Any] | None = None,
    ) -> str | None:
        """Record one completed E2B sandbox run."""
        ...


class DatabaseCostTracker:
    """CostTracker implementation backed by the shared repository."""

    def __init__(
        self,
        repository: CostEventRepository,
        *,
        e2b_pricing: E2BPricing,
    ) -> None:
        self._repository = repository
        self._e2b_pricing = e2b_pricing

    async def record_openrouter_llm_call(
        self,
        *,
        attribution: CostAttribution,
        response_json: dict[str, Any] | None,
        model_id: str | None,
        managed: bool,
        started_at: datetime | None = None,
        ended_at: datetime | None = None,
    ) -> str | None:
        breakdown = extract_openrouter_cost(response_json, model_id=model_id)
        if breakdown is None:
            return None
        cost = PiProviderCost(
            provider="openrouter",
            provider_request_id=breakdown.provider_request_id,
            model=breakdown.model,
            input_tokens=breakdown.input_tokens,
            cached_input_tokens=breakdown.cached_input_tokens,
            reasoning_tokens=breakdown.reasoning_tokens,
            output_tokens=breakdown.output_tokens,
            input_cost_usd=decimal_to_string(breakdown.input_cost_usd),
            cached_input_cost_usd=decimal_to_string(breakdown.cached_input_cost_usd),
            reasoning_cost_usd=decimal_to_string(breakdown.reasoning_cost_usd),
            output_cost_usd=decimal_to_string(breakdown.output_cost_usd),
            total_cost_usd=str(breakdown.total_cost_usd),
            started_at=started_at.isoformat() if started_at else "",
            ended_at=ended_at.isoformat() if ended_at else "",
            managed=managed,
        )
        return await self.record_llm_call(
            attribution=attribution,
            cost=cost,
            started_at=started_at,
            ended_at=ended_at,
        )

    async def record_llm_call(
        self,
        *,
        attribution: CostAttribution,
        cost: PiProviderCost,
        started_at: datetime | None = None,
        ended_at: datetime | None = None,
    ) -> str | None:
        event = CostEvent(
            attribution=attribution,
            kind=CostEventKind.OPENROUTER_LLM_CALL,
            provider=CostEventProvider(cost.provider),
            managed=cost.managed,
            provider_request_id=cost.provider_request_id,
            model=cost.model,
            input_tokens=cost.input_tokens,
            cached_input_tokens=cost.cached_input_tokens,
            reasoning_tokens=cost.reasoning_tokens,
            output_tokens=cost.output_tokens,
            input_cost_usd=(
                None if cost.input_cost_usd is None else as_decimal(cost.input_cost_usd)
            ),
            cached_input_cost_usd=(
                None
                if cost.cached_input_cost_usd is None
                else as_decimal(cost.cached_input_cost_usd)
            ),
            reasoning_cost_usd=(
                None
                if cost.reasoning_cost_usd is None
                else as_decimal(cost.reasoning_cost_usd)
            ),
            output_cost_usd=(
                None
                if cost.output_cost_usd is None
                else as_decimal(cost.output_cost_usd)
            ),
            total_cost_usd=as_decimal(cost.total_cost_usd),
            started_at=started_at,
            ended_at=ended_at,
            metadata_json=cost.metadata_json or {},
        )
        try:
            return await self._repository.record_once_by_provider_request_id(event)
        except Exception:
            # Never let cost-tracking failures break a running turn — log and move on.
            logger.exception(
                "cost_tracking.llm_record_failed",
                extra={
                    "session_id": attribution.session_id,
                    "model_id": cost.model,
                },
            )
            return None

    async def record_e2b_sandbox_runtime(
        self,
        *,
        attribution: CostAttribution,
        sandbox_id: str | None,
        cpu_count: int | None,
        memory_mb: int | None,
        started_at: datetime,
        ended_at: datetime,
        managed: bool,
        metadata_json: dict[str, Any] | None = None,
    ) -> str | None:
        breakdown = compute_e2b_sandbox_cost(
            started_at=started_at,
            ended_at=ended_at,
            cpu_count=cpu_count,
            memory_mb=memory_mb,
            pricing=self._e2b_pricing,
        )
        event = CostEvent(
            attribution=attribution,
            kind=CostEventKind.E2B_SANDBOX_RUNTIME,
            provider=CostEventProvider.E2B,
            managed=managed,
            provider_request_id=sandbox_id,
            cpu_count=breakdown.cpu_count,
            memory_mb=breakdown.memory_mb,
            duration_ms=breakdown.duration_ms,
            vcpu_cost_usd=breakdown.vcpu_cost_usd,
            memory_cost_usd=breakdown.memory_cost_usd,
            total_cost_usd=breakdown.total_cost_usd,
            started_at=started_at,
            ended_at=ended_at,
            metadata_json=metadata_json or {},
        )
        try:
            return await self._repository.record(event)
        except Exception:
            logger.exception(
                "cost_tracking.e2b_record_failed",
                extra={
                    "session_id": attribution.session_id,
                    "sandbox_id": sandbox_id,
                },
            )
            return None
