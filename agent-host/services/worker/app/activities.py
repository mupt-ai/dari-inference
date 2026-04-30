"""Temporal activities for managed session execution."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import time

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from temporalio import activity

from agent_host.application import SessionExecutionService
from agent_host.contracts import (
    ClaimedQueuedMessage,
    MessageResponse,
    PiCompletedToolCall,
    PiLoopPreparedTurn,
    PiManagedCustomTool,
    PiManagedSkill,
    PiProviderCallRequest,
    PiProviderCallResult,
    PiProviderCost,
    PiSteppableAdvanceRequest,
    PiSteppableAdvanceResult,
    PiToolExecutionContext,
    PiToolExecutionRequest,
    PiWorkflowKernelInitializeRequest,
    PiWorkflowKernelInitializeResult,
    PiWorkflowKernelStepRequest,
    PiWorkflowKernelStepResult,
    PiWorkflowSnapshotRef,
    PreparedSessionExecution,
    SessionTurnEvent,
    SessionTurnResult,
)
from agent_host.db import Session as SessionRecord, SessionSandbox
from agent_host.execution import (
    CostAttribution,
    CostTracker,
    PiAiProviderExecutor,
    PiSandboxKernelExecutor,
    PiSteppableRpcExecutor,
    PiToolSandboxExecutor,
    SessionSandboxManager,
)
from agent_host.observability import capture as capture_event
from app.activity_names import (
    CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
    COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME,
    PERSIST_PI_KERNEL_PROGRESS_ACTIVITY_NAME,
    PI_LOOP_INITIALIZE_ACTIVITY_NAME,
    PI_LOOP_STEP_ACTIVITY_NAME,
    PI_STEPPABLE_ADVANCE_ACTIVITY_NAME,
    PREPARE_SESSION_EXECUTION_ACTIVITY_NAME,
    PROVISION_SESSION_SANDBOX_ACTIVITY_NAME,
    RECORD_PROVIDER_COST_ACTIVITY_NAME,
    RUN_PROVIDER_CALL_ACTIVITY_NAME,
    RUN_TOOL_CALL_ACTIVITY_NAME,
    SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME,
)


class SessionWorkflowActivities:
    """DB-backed activity implementations for one session workflow."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        execution_service: SessionExecutionService,
        cost_tracker: CostTracker,
        pi_tool_sandbox_executor: PiToolSandboxExecutor,
        session_sandbox_manager: SessionSandboxManager,
        pi_sandbox_kernel_executor: PiSandboxKernelExecutor | None = None,
        pi_steppable_rpc_executor: PiSteppableRpcExecutor | None = None,
        pi_provider_executor: PiAiProviderExecutor | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._execution_service = execution_service
        self._cost_tracker = cost_tracker
        self._pi_tool_sandbox_executor = pi_tool_sandbox_executor
        self._pi_sandbox_kernel_executor = pi_sandbox_kernel_executor
        self._pi_steppable_rpc_executor = pi_steppable_rpc_executor
        self._pi_provider_executor = pi_provider_executor
        self._session_sandbox_manager = session_sandbox_manager

    @activity.defn(name=CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME)
    async def claim_next_queued_message(
        self,
        session_id: str,
    ) -> ClaimedQueuedMessage | None:
        """Claim the next queued message in order for one session."""
        return await self._execution_service.claim_next_queued_message(
            session_id=session_id,
        )

    @activity.defn(name=PREPARE_SESSION_EXECUTION_ACTIVITY_NAME)
    async def prepare_session_execution(
        self,
        session_id: str,
        message_id: str,
    ) -> PiLoopPreparedTurn:
        """Load the minimal PI loop bootstrap payload for one claimed message."""
        prepared = await self._execution_service.prepare_session_execution(
            session_id=session_id,
            message_id=message_id,
        )
        return prepared.as_pi_loop_prepared_turn()

    @activity.defn(name=PROVISION_SESSION_SANDBOX_ACTIVITY_NAME)
    async def provision_session_sandbox(
        self,
        session_id: str,
        message_id: str,
    ) -> None:
        """Provision or reconnect the sandbox for one prepared session turn."""
        prepared = await self._execution_service.prepare_session_execution(
            session_id=session_id,
            message_id=message_id,
        )
        started_at = time.monotonic()
        acquisition = await self._pi_tool_sandbox_executor.acquire_session_sandbox(
            prepared=prepared
        )
        capture_event(
            "sandbox.provisioned",
            distinct_id=prepared.created_by_user_id or prepared.session_id,
            organization_id=prepared.organization_id,
            properties={
                "session_id": prepared.session_id,
                "session_sandbox_id": acquisition.session_sandbox_id,
                "duration_ms": int((time.monotonic() - started_at) * 1000),
                "was_cached": prepared.session_sandbox_id is not None,
            },
        )

    @activity.defn(name=PI_LOOP_INITIALIZE_ACTIVITY_NAME)
    async def pi_loop_initialize(
        self,
        request: PiWorkflowKernelInitializeRequest,
    ) -> PiWorkflowKernelInitializeResult:
        """Initialize native PI state inside the session sandbox."""
        if self._pi_sandbox_kernel_executor is None:
            raise RuntimeError("PI sandbox kernel executor is not configured.")
        prepared = await self._execution_service.prepare_session_execution(
            session_id=request.session_id,
            message_id=request.message_id,
        )
        return await self._pi_sandbox_kernel_executor.initialize(
            prepared=prepared,
            request=request,
        )

    @activity.defn(name=PI_LOOP_STEP_ACTIVITY_NAME)
    async def pi_loop_step(
        self,
        request: PiWorkflowKernelStepRequest,
    ) -> PiWorkflowKernelStepResult:
        """Advance native PI stepped mode inside the session sandbox."""
        if self._pi_sandbox_kernel_executor is None:
            raise RuntimeError("PI sandbox kernel executor is not configured.")
        prepared = await self._execution_service.prepare_session_execution(
            session_id=request.state.session_id,
            message_id=request.state.message_id,
        )
        return await self._pi_sandbox_kernel_executor.step(
            prepared=prepared,
            request=request,
        )

    @activity.defn(name=PI_STEPPABLE_ADVANCE_ACTIVITY_NAME)
    async def pi_steppable_advance(
        self,
        request: PiSteppableAdvanceRequest,
    ) -> PiSteppableAdvanceResult:
        """Advance upstream PI steppable RPC inside the session sandbox."""
        if self._pi_steppable_rpc_executor is None:
            raise RuntimeError("PI steppable RPC executor is not configured.")
        prepared = await self._execution_service.prepare_session_execution(
            session_id=request.state.session_id,
            message_id=request.state.message_id,
        )
        return await self._pi_steppable_rpc_executor.advance(
            prepared=prepared,
            request=request,
        )

    @activity.defn(name=RUN_PROVIDER_CALL_ACTIVITY_NAME)
    async def run_provider_call(
        self,
        session_id: str,
        message_id: str,
        request: PiProviderCallRequest,
    ) -> PiProviderCallResult:
        """Execute a PI provider call through the Node pi-ai SDK."""
        del session_id, message_id
        if self._pi_provider_executor is None:
            raise RuntimeError("PI provider executor is not configured.")
        return await self._pi_provider_executor.run_provider_call(request)

    @activity.defn(name=PERSIST_PI_KERNEL_PROGRESS_ACTIVITY_NAME)
    async def persist_pi_kernel_progress(
        self,
        session_id: str,
        message_id: str,
        snapshot_ref: PiWorkflowSnapshotRef,
        events: tuple[SessionTurnEvent, ...] = (),
    ) -> None:
        """Persist the snapshot ref and any emitted turn events."""
        await self._execution_service.persist_pi_kernel_progress(
            session_id=session_id,
            message_id=message_id,
            snapshot_ref=snapshot_ref,
            events=events,
        )

    @activity.defn(name=RECORD_PROVIDER_COST_ACTIVITY_NAME)
    async def record_provider_cost(
        self,
        session_id: str,
        message_id: str,
        cost: PiProviderCost | dict[str, object],
    ) -> None:
        """Persist provider cost metadata returned by the TS PI provider activity."""
        cost_payload = _coerce_provider_cost(cost)
        attribution = await self._load_cost_attribution(
            session_id=session_id,
            message_id=message_id,
        )
        if attribution is None:
            return
        await self._cost_tracker.record_openrouter_llm_call(
            attribution=attribution,
            response_json=_openrouter_response_json(cost_payload),
            model_id=cost_payload.model,
            managed=True,
            started_at=_parse_datetime(cost_payload.started_at),
            ended_at=_parse_datetime(cost_payload.ended_at),
        )

    async def _load_cost_attribution(
        self,
        *,
        session_id: str,
        message_id: str,
    ) -> CostAttribution | None:
        async with self._session_factory() as session:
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

    @activity.defn(name=RUN_TOOL_CALL_ACTIVITY_NAME)
    async def run_tool_call(
        self,
        session_id_or_context: str
        | PreparedSessionExecution
        | PiToolExecutionContext
        | dict[str, object],
        message_id_or_request: str | PiToolExecutionRequest,
        request: PiToolExecutionRequest | None = None,
    ) -> PiCompletedToolCall:
        """Execute one prepared PI tool call against the session sandbox."""
        if isinstance(session_id_or_context, str):
            if not isinstance(message_id_or_request, str) or request is None:
                raise RuntimeError(
                    "run_tool_call requires session_id, message_id, and request."
                )
            prepared = await self._execution_service.prepare_session_execution(
                session_id=session_id_or_context,
                message_id=message_id_or_request,
            )
            return await self._pi_tool_sandbox_executor.execute_tool_call(
                prepared=prepared,
                request=request,
            )

        # Compatibility for already-scheduled workflows from the previous
        # contract, which passed the full PreparedSessionExecution payload.
        if not isinstance(message_id_or_request, PiToolExecutionRequest):
            raise RuntimeError("Expected tool execution request payload.")
        prepared = _coerce_prepared_execution(session_id_or_context)
        if prepared is not None:
            return await self._pi_tool_sandbox_executor.execute_tool_call(
                prepared=prepared,
                request=message_id_or_request,
            )
        resolved_tool_context = _coerce_tool_execution_context(session_id_or_context)
        return await self._pi_tool_sandbox_executor.execute_tool_call(
            tool_context=resolved_tool_context,
            request=message_id_or_request,
        )

    @activity.defn(name=SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME)
    async def suspend_session_sandbox_if_present(
        self,
        session_id: str,
    ) -> None:
        """Pause any existing session sandbox for the given session."""
        async with self._session_factory() as session:
            result = await session.execute(
                select(SessionSandbox.id).where(SessionSandbox.session_id == session_id)
            )
            session_sandbox_id = result.scalar_one_or_none()
            attribution = await _load_session_attribution(session, session_id)

        if session_sandbox_id is None:
            return
        await self._session_sandbox_manager.suspend_session_sandbox(session_sandbox_id)
        capture_event(
            "sandbox.suspended",
            distinct_id=attribution.user_id or session_id,
            organization_id=attribution.organization_id,
            properties={
                "session_id": session_id,
                "session_sandbox_id": session_sandbox_id,
            },
        )

    @activity.defn(name=COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME)
    async def complete_processed_message(
        self,
        session_id: str,
        message_id: str,
        result: SessionTurnResult,
    ) -> MessageResponse:
        """Persist the terminal state for one claimed message."""
        response = await self._execution_service.complete_processed_message(
            session_id=session_id,
            message_id=message_id,
            result=result,
        )
        async with self._session_factory() as session:
            attribution = await _load_session_attribution(session, session_id)
        capture_event(
            "session.turn_completed",
            distinct_id=attribution.user_id or session_id,
            organization_id=attribution.organization_id,
            properties={
                "session_id": session_id,
                "message_id": message_id,
                "status": result.status,
            },
        )
        return response


@dataclass(frozen=True, slots=True)
class _ProviderCostPayload:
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
class _SessionAttribution:
    """Owner/user attribution loaded from one session row."""

    user_id: str | None
    organization_id: str | None


async def _load_session_attribution(
    session: AsyncSession, session_id: str
) -> _SessionAttribution:
    result = await session.execute(
        select(
            SessionRecord.created_by_user_id,
            SessionRecord.organization_id,
        ).where(SessionRecord.id == session_id)
    )
    row = result.one_or_none()
    if row is None:
        return _SessionAttribution(user_id=None, organization_id=None)
    user_id, organization_id = row
    return _SessionAttribution(user_id=user_id, organization_id=organization_id)


def _coerce_provider_cost(
    cost: PiProviderCost | dict[str, object],
) -> _ProviderCostPayload:
    if isinstance(cost, PiProviderCost):
        return _ProviderCostPayload(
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
    return _ProviderCostPayload(
        provider=_require_string(cost, "provider"),
        model=_require_string(cost, "model"),
        input_tokens=_require_int(cost, "input_tokens"),
        cached_input_tokens=_require_int(cost, "cached_input_tokens"),
        reasoning_tokens=_require_int(cost, "reasoning_tokens"),
        output_tokens=_require_int(cost, "output_tokens"),
        total_cost_usd=_require_string(cost, "total_cost_usd"),
        provider_request_id=_optional_string(cost, "provider_request_id"),
        input_cost_usd=_optional_string(cost, "input_cost_usd"),
        cached_input_cost_usd=_optional_string(cost, "cached_input_cost_usd"),
        reasoning_cost_usd=_optional_string(cost, "reasoning_cost_usd"),
        output_cost_usd=_optional_string(cost, "output_cost_usd"),
        started_at=_optional_string(cost, "started_at"),
        ended_at=_optional_string(cost, "ended_at"),
        metadata_json=(
            cost.get("metadata_json")
            if isinstance(cost.get("metadata_json"), dict)
            else None
        ),
    )


def _openrouter_response_json(cost: _ProviderCostPayload) -> dict[str, object]:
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


def _parse_datetime(value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise RuntimeError(
            f"Expected ISO datetime provider cost field, got {value!r}."
        ) from exc


def _coerce_tool_execution_context(
    payload: object,
) -> PiToolExecutionContext:
    if isinstance(payload, PiToolExecutionContext):
        return payload
    if isinstance(payload, PreparedSessionExecution):
        return payload.as_tool_execution_context()
    if isinstance(payload, dict):
        return PiToolExecutionContext(
            session_id=_require_string(payload, "session_id"),
            message_id=_require_string(payload, "message_id"),
            attempt=_require_int(payload, "attempt"),
            version_id=_require_string(payload, "version_id"),
            session_sandbox_id=_optional_string(payload, "session_sandbox_id"),
            organization_id=_optional_string(payload, "organization_id"),
            created_by_user_id=_optional_string(payload, "created_by_user_id"),
        )
    raise RuntimeError("Unexpected PI tool execution context payload.")


def _coerce_prepared_execution(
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
            object_key=_require_string(snapshot_payload, "object_key"),
            bucket=_optional_string(snapshot_payload, "bucket"),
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
                name=_require_string(item, "name"),
                description=_require_string(item, "description"),
                input_schema_json=input_schema_json,
                runtime=_require_string(item, "runtime"),
                handler=_require_string(item, "handler"),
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
                name=_require_string(item, "name"),
                description=_require_string(item, "description"),
                location=_require_string(item, "location"),
                base_dir=_require_string(item, "base_dir"),
                content=_require_string_or_empty(item, "content"),
                disable_model_invocation=(item.get("disable_model_invocation") is True),
            )
        )

    message_parts = payload.get("message_parts")
    if not isinstance(message_parts, list):
        raise RuntimeError("Expected list field 'message_parts'.")
    llm_config_json = payload.get("llm_config_json")
    return PreparedSessionExecution(
        session_id=_require_string(payload, "session_id"),
        message_id=_require_string(payload, "message_id"),
        attempt=_require_int(payload, "attempt"),
        version_id=_require_string(payload, "version_id"),
        message_parts=message_parts,
        version_runtime_metadata_json=payload.get("version_runtime_metadata_json"),
        session_sandbox_id=_optional_string(payload, "session_sandbox_id"),
        snapshot_ref=snapshot_ref,
        llm_config_json=llm_config_json if isinstance(llm_config_json, dict) else None,
        managed_skills=tuple(managed_skills),
        managed_custom_tools=tuple(managed_custom_tools),
        organization_id=_optional_string(payload, "organization_id"),
        created_by_user_id=_optional_string(payload, "created_by_user_id"),
    )


def _require_string(payload: dict[str, object], key: str) -> str:
    value = payload.get(key)
    if isinstance(value, str) and value:
        return value
    raise RuntimeError(f"Expected string field {key!r} in PI tool execution context.")


def _optional_string(payload: dict[str, object], key: str) -> str | None:
    value = payload.get(key)
    if value is None:
        return None
    if isinstance(value, str):
        return value
    raise RuntimeError(f"Expected optional string field {key!r}.")


def _require_int(payload: dict[str, object], key: str) -> int:
    value = payload.get(key)
    if isinstance(value, int):
        return value
    raise RuntimeError(f"Expected integer field {key!r} in PI tool execution context.")


def _optional_int(payload: dict[str, object], key: str) -> int | None:
    value = payload.get(key)
    if value is None:
        return None
    if isinstance(value, int):
        return value
    raise RuntimeError(f"Expected optional integer field {key!r}.")


def _require_string_or_empty(payload: dict[str, object], key: str) -> str:
    value = payload.get(key)
    if isinstance(value, str):
        return value
    raise RuntimeError(f"Expected string field {key!r} in PI tool execution context.")
