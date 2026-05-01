"""Support code for Temporal session workflow activities."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_host.contracts import PiProviderCost
from agent_host.db import Session as SessionRecord
from agent_host.execution import CostAttribution


@dataclass(frozen=True, slots=True)
class ProviderCostPayload:
    provider: str
    model: str
    input_tokens: int
    cached_input_tokens: int
    reasoning_tokens: int
    output_tokens: int
    total_cost_usd: str
    provider_request_id: str | None = None
    input_cost_usd: str | None = None
    cached_input_cost_usd: str | None = None
    reasoning_cost_usd: str | None = None
    output_cost_usd: str | None = None
    started_at: str | None = None
    ended_at: str | None = None
    metadata_json: dict | None = None
    managed: bool = True


@dataclass(frozen=True, slots=True)
class SessionAttribution:
    """Owner/user attribution loaded from one session row."""

    user_id: str | None
    organization_id: str | None


async def load_cost_attribution(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    session_id: str,
    message_id: str,
) -> CostAttribution | None:
    async with session_factory() as session:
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


def coerce_provider_cost(
    cost: PiProviderCost | dict[str, object],
) -> ProviderCostPayload:
    if isinstance(cost, PiProviderCost):
        return ProviderCostPayload(
            provider=cost.provider,
            model=cost.model,
            input_tokens=cost.input_tokens,
            cached_input_tokens=cost.cached_input_tokens,
            reasoning_tokens=cost.reasoning_tokens,
            output_tokens=cost.output_tokens,
            total_cost_usd=cost.total_cost_usd,
            provider_request_id=cost.provider_request_id,
            input_cost_usd=cost.input_cost_usd,
            cached_input_cost_usd=cost.cached_input_cost_usd,
            reasoning_cost_usd=cost.reasoning_cost_usd,
            output_cost_usd=cost.output_cost_usd,
            started_at=cost.started_at,
            ended_at=cost.ended_at,
            metadata_json=cost.metadata_json,
            managed=cost.managed,
        )
    if not isinstance(cost, dict):
        raise RuntimeError("Expected provider cost payload.")
    return ProviderCostPayload(
        provider=require_string(cost, "provider"),
        model=require_string(cost, "model"),
        input_tokens=require_int(cost, "input_tokens"),
        cached_input_tokens=require_int(cost, "cached_input_tokens"),
        reasoning_tokens=require_int(cost, "reasoning_tokens"),
        output_tokens=require_int(cost, "output_tokens"),
        total_cost_usd=require_string(cost, "total_cost_usd"),
        provider_request_id=optional_string(cost, "provider_request_id"),
        input_cost_usd=optional_string(cost, "input_cost_usd"),
        cached_input_cost_usd=optional_string(cost, "cached_input_cost_usd"),
        reasoning_cost_usd=optional_string(cost, "reasoning_cost_usd"),
        output_cost_usd=optional_string(cost, "output_cost_usd"),
        started_at=optional_string(cost, "started_at"),
        ended_at=optional_string(cost, "ended_at"),
        metadata_json=(
            cost.get("metadata_json")
            if isinstance(cost.get("metadata_json"), dict)
            else None
        ),
        managed=_optional_bool(cost, "managed", default=True),
    )


def openrouter_response_json(cost: ProviderCostPayload) -> dict[str, object]:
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


def parse_datetime(value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise RuntimeError(
            f"Expected ISO datetime provider cost field, got {value!r}."
        ) from exc


def require_string(payload: dict[str, object], key: str) -> str:
    value = payload.get(key)
    if isinstance(value, str) and value:
        return value
    raise RuntimeError(f"Expected string field {key!r} in PI tool execution context.")


def optional_string(payload: dict[str, object], key: str) -> str | None:
    value = payload.get(key)
    if value is None:
        return None
    if isinstance(value, str):
        return value
    raise RuntimeError(f"Expected optional string field {key!r}.")


def require_int(payload: dict[str, object], key: str) -> int:
    value = payload.get(key)
    if isinstance(value, int):
        return value
    raise RuntimeError(f"Expected integer field {key!r} in PI tool execution context.")


def _optional_bool(
    payload: dict[str, object],
    key: str,
    *,
    default: bool,
) -> bool:
    value = payload.get(key)
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    raise RuntimeError(f"Expected optional boolean field {key!r}.")
