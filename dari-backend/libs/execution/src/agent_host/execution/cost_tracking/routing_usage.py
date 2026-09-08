"""Record cost events for routing-API LLM calls billed to Dari-managed keys."""

from __future__ import annotations

from decimal import Decimal

from agent_host.contracts import RecordRoutingUsagePayload

from .events import (
    CostAttribution,
    CostEvent,
    CostEventKind,
    CostEventProvider,
)
from .repository import CostEventRepository

ROUTING_REQUESTED_MODEL = "dari/routing"


class RoutingUsageRecorder:
    """Persist one managed cost event per direct routing-API LLM call.

    Agent-session router traffic is billed by the session worker; this
    recorder only covers calls that reach the routing runtime with an
    org routing API key and a Dari-managed provider key.
    """

    def __init__(self, repository: CostEventRepository) -> None:
        self._repository = repository

    async def record_llm_call(self, usage: RecordRoutingUsagePayload) -> str:
        event = CostEvent(
            attribution=CostAttribution(organization_id=usage.organization_id),
            kind=CostEventKind.LLM_CALL,
            provider=CostEventProvider(usage.provider),
            managed=True,
            provider_request_id=usage.provider_request_id,
            model=usage.model,
            input_tokens=usage.input_tokens,
            cached_input_tokens=usage.cached_input_tokens,
            reasoning_tokens=0,
            output_tokens=usage.output_tokens,
            input_cost_usd=usage.input_cost_usd,
            cached_input_cost_usd=usage.cached_input_cost_usd,
            reasoning_cost_usd=Decimal("0"),
            output_cost_usd=usage.output_cost_usd,
            total_cost_usd=usage.total_cost_usd,
            started_at=usage.started_at,
            ended_at=usage.ended_at,
            metadata_json={
                "source": "routing_api",
                "router_id": usage.router_id,
                "requested_model": ROUTING_REQUESTED_MODEL,
                "selected_model": usage.model,
                "usage_estimated": usage.usage_estimated,
            },
        )
        return await self._repository.record_once_by_provider_request_id(event)
