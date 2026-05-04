"""Support code for Temporal session workflow activities."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import PiProviderCost
from agent_host.db import Session as SessionRecord
from agent_host.execution import CostAttribution


@dataclass(frozen=True, slots=True)
class SessionAttribution:
    """Owner/user attribution loaded from one session row."""

    user_id: str | None
    organization_id: str | None


async def load_cost_attribution(
    session: AsyncSession,
    *,
    session_id: str,
    message_id: str,
) -> CostAttribution | None:
    session_record = await session.get(SessionRecord, session_id)
    if session_record is None:
        return None
    return CostAttribution(
        organization_id=session_record.organization_id,
        agent_id=session_record.agent_id,
        version_id=session_record.version_id,
        session_id=session_id,
        message_id=message_id,
    )


async def load_session_attribution(
    session: AsyncSession, session_id: str
) -> SessionAttribution:
    result = await session.execute(
        select(
            SessionRecord.created_by_user_id,
            SessionRecord.organization_id,
        ).where(SessionRecord.id == session_id)
    )
    row = result.one_or_none()
    if row is None:
        return SessionAttribution(user_id=None, organization_id=None)
    user_id, organization_id = row
    return SessionAttribution(user_id=user_id, organization_id=organization_id)


def openrouter_response_json(cost: PiProviderCost) -> dict[str, object]:
    return {
        "id": cost.provider_request_id,
        "model": cost.model,
        "usage": {
            "cost": cost.total_cost_usd,
            "prompt_tokens": cost.input_tokens,
            "completion_tokens": cost.output_tokens,
            "prompt_tokens_details": {"cached_tokens": cost.cached_input_tokens},
            "completion_tokens_details": {"reasoning_tokens": cost.reasoning_tokens},
            "cost_details": {
                "prompt_cost": cost.input_cost_usd,
                "cached_prompt_cost": cost.cached_input_cost_usd,
                "reasoning_cost": cost.reasoning_cost_usd,
                "completion_cost": cost.output_cost_usd,
            },
        },
    }
