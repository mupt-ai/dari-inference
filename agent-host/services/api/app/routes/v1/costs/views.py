"""Public cost-summary routes for org / agent / session scopes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    AgentAccessError,
    AgentNotFoundError,
    CostEventService,
    CostSummary,
    OrganizationAccessError,
    SessionAccessError,
    SessionNotFoundError,
)
from agent_host.contracts import (
    CostLlmTotalsBody,
    CostSandboxTotalsBody,
    CostSummaryResponseBody,
)
from app.dependencies import (
    get_cost_event_service,
    get_db_session,
    get_principal_id,
)

router = APIRouter(prefix="/costs", tags=["costs"])


@router.get(
    "/organizations/{organization_id}",
    response_model=CostSummaryResponseBody,
)
async def get_organization_cost_summary(
    organization_id: str,
    principal_id: str = Depends(get_principal_id),
    session: AsyncSession = Depends(get_db_session),
    cost_event_service: CostEventService = Depends(get_cost_event_service),
) -> CostSummaryResponseBody:
    """Aggregate spend for one organization."""
    try:
        summary = await cost_event_service.get_organization_cost_summary(
            session,
            organization_id=organization_id,
            principal_id=principal_id,
        )
    except OrganizationAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return _to_response_body(summary)


@router.get(
    "/agents/{agent_id}",
    response_model=CostSummaryResponseBody,
)
async def get_agent_cost_summary(
    agent_id: str,
    principal_id: str = Depends(get_principal_id),
    session: AsyncSession = Depends(get_db_session),
    cost_event_service: CostEventService = Depends(get_cost_event_service),
) -> CostSummaryResponseBody:
    """Aggregate spend for one agent."""
    try:
        summary = await cost_event_service.get_agent_cost_summary(
            session,
            agent_id=agent_id,
            principal_id=principal_id,
        )
    except AgentNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AgentAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return _to_response_body(summary)


@router.get(
    "/sessions/{session_id}",
    response_model=CostSummaryResponseBody,
)
async def get_session_cost_summary(
    session_id: str,
    principal_id: str = Depends(get_principal_id),
    session: AsyncSession = Depends(get_db_session),
    cost_event_service: CostEventService = Depends(get_cost_event_service),
) -> CostSummaryResponseBody:
    """Aggregate spend for one session."""
    try:
        summary = await cost_event_service.get_session_cost_summary(
            session,
            session_id=session_id,
            principal_id=principal_id,
        )
    except SessionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SessionAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return _to_response_body(summary)


def _to_response_body(summary: CostSummary) -> CostSummaryResponseBody:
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
    )
