"""Support code for Temporal session workflow activities."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_host.contracts import (
    PiManagedCustomTool,
    PiManagedSkill,
    PiProviderCost,
    PiToolExecutionContext,
    PiWorkflowSnapshotRef,
    PreparedSessionExecution,
)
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


def coerce_tool_execution_context(
    payload: object,
) -> PiToolExecutionContext:
    if isinstance(payload, PiToolExecutionContext):
        return payload
    if isinstance(payload, PreparedSessionExecution):
        return payload.as_tool_execution_context()
    if isinstance(payload, dict):
        return PiToolExecutionContext(
            session_id=require_string(payload, "session_id"),
            message_id=require_string(payload, "message_id"),
            attempt=require_int(payload, "attempt"),
            version_id=require_string(payload, "version_id"),
            session_sandbox_id=optional_string(payload, "session_sandbox_id"),
            organization_id=optional_string(payload, "organization_id"),
            created_by_user_id=optional_string(payload, "created_by_user_id"),
        )
    raise RuntimeError("Unexpected PI tool execution context payload.")


def coerce_prepared_execution(
    payload: object,
) -> PreparedSessionExecution | None:
    if isinstance(payload, PreparedSessionExecution):
        return payload
    if not isinstance(payload, dict):
        return None
    required_keys = {
        "session_id",
        "message_id",
        "attempt",
        "version_id",
        "message_parts",
        "version_runtime_metadata_json",
    }
    if not required_keys.issubset(payload):
        return None

    snapshot_ref = None
    snapshot_payload = payload.get("snapshot_ref")
    if snapshot_payload is not None:
        if not isinstance(snapshot_payload, dict):
            raise RuntimeError("Expected object field 'snapshot_ref'.")
        schema_version = snapshot_payload.get("schema_version")
        snapshot_ref = PiWorkflowSnapshotRef(
            object_key=require_string(snapshot_payload, "object_key"),
            bucket=optional_string(snapshot_payload, "bucket"),
            schema_version=schema_version if isinstance(schema_version, int) else 1,
        )

    managed_custom_tools_payload = payload.get("managed_custom_tools") or []
    if not isinstance(managed_custom_tools_payload, list):
        raise RuntimeError("Expected list field 'managed_custom_tools'.")
    managed_custom_tools: list[PiManagedCustomTool] = []
    for item in managed_custom_tools_payload:
        if not isinstance(item, dict):
            raise RuntimeError("Expected managed_custom_tools entries to be objects.")
        input_schema_json = item.get("input_schema_json")
        if not isinstance(input_schema_json, dict):
            raise RuntimeError(
                "Expected managed_custom_tools input_schema_json values to be objects."
            )
        managed_custom_tools.append(
            PiManagedCustomTool(
                name=require_string(item, "name"),
                description=require_string(item, "description"),
                input_schema_json=input_schema_json,
                runtime=require_string(item, "runtime"),
                handler=require_string(item, "handler"),
                retries=(
                    item.get("retries")
                    if isinstance(item.get("retries"), int)
                    else None
                ),
                timeout_seconds=(
                    item.get("timeout_seconds")
                    if isinstance(item.get("timeout_seconds"), int)
                    else None
                ),
            )
        )

    managed_skills_payload = payload.get("managed_skills") or []
    if not isinstance(managed_skills_payload, list):
        raise RuntimeError("Expected list field 'managed_skills'.")
    managed_skills: list[PiManagedSkill] = []
    for item in managed_skills_payload:
        if not isinstance(item, dict):
            raise RuntimeError("Expected managed_skills entries to be objects.")
        managed_skills.append(
            PiManagedSkill(
                name=require_string(item, "name"),
                description=require_string(item, "description"),
                location=require_string(item, "location"),
                base_dir=require_string(item, "base_dir"),
                content=require_string_or_empty(item, "content"),
                disable_model_invocation=(item.get("disable_model_invocation") is True),
            )
        )

    message_parts = payload.get("message_parts")
    if not isinstance(message_parts, list):
        raise RuntimeError("Expected list field 'message_parts'.")
    llm_config_json = payload.get("llm_config_json")
    return PreparedSessionExecution(
        session_id=require_string(payload, "session_id"),
        message_id=require_string(payload, "message_id"),
        attempt=require_int(payload, "attempt"),
        version_id=require_string(payload, "version_id"),
        message_parts=message_parts,
        version_runtime_metadata_json=payload.get("version_runtime_metadata_json"),
        session_sandbox_id=optional_string(payload, "session_sandbox_id"),
        snapshot_ref=snapshot_ref,
        llm_config_json=llm_config_json if isinstance(llm_config_json, dict) else None,
        managed_skills=tuple(managed_skills),
        managed_custom_tools=tuple(managed_custom_tools),
        organization_id=optional_string(payload, "organization_id"),
        created_by_user_id=optional_string(payload, "created_by_user_id"),
    )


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


def require_string_or_empty(payload: dict[str, object], key: str) -> str:
    value = payload.get(key)
    if isinstance(value, str):
        return value
    raise RuntimeError(f"Expected string field {key!r} in PI tool execution context.")
