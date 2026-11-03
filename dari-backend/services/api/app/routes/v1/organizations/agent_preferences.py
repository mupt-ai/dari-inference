"""User-owned launcher preferences shared across computers."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.db.models import OrganizationMembership
from app.dependencies import (
    OrganizationRouteAuthContext,
    get_db_session,
    get_organization_route_auth_context,
)

Agent = Literal["claude", "codex", "opencode", "pi", "muse", "openclaw", "hermes"]
router = APIRouter(
    prefix="/organizations/{organization_id}/agent-preferences", tags=["organizations"]
)


class AgentPreferences(BaseModel):
    model_config = ConfigDict(extra="forbid")
    subscription_opt_out: bool = False


async def _membership(
    session: AsyncSession, org: OrganizationRouteAuthContext, *, lock: bool = False
) -> OrganizationMembership:
    query = select(OrganizationMembership).where(
        OrganizationMembership.organization_id == org.organization_id,
        OrganizationMembership.user_id == org.user_id,
    )
    if lock:
        query = query.with_for_update()
    membership = await session.scalar(query)
    if membership is None:
        raise HTTPException(status_code=403, detail="Organization membership required")
    return membership


@router.get("/{agent}", response_model=AgentPreferences)
async def get_agent_preferences(
    agent: Agent,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
) -> AgentPreferences:
    membership = await _membership(session, org)
    return AgentPreferences(
        subscription_opt_out=(membership.agent_preferences or {}).get(agent, False)
    )


@router.put("/{agent}", response_model=AgentPreferences)
async def put_agent_preferences(
    agent: Agent,
    payload: AgentPreferences,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
) -> AgentPreferences:
    membership = await _membership(session, org, lock=True)
    membership.agent_preferences = {
        **(membership.agent_preferences or {}),
        agent: payload.subscription_opt_out,
    }
    await session.commit()
    return payload
