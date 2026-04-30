"""Temporal activities for managed session execution."""

from __future__ import annotations

from dataclasses import dataclass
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
    PiNormalizedAssistantEvent,
    PiPreparedCompactionRequest,
    PiPreparedProviderRequest,
    PiProviderCallRequest,
    PiProviderCallResult,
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
    PiOpenAIResponsesExecutor,
    PiSandboxKernelExecutor,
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
    PREPARE_SESSION_EXECUTION_ACTIVITY_NAME,
    PROVISION_SESSION_SANDBOX_ACTIVITY_NAME,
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
        pi_openai_responses_executor: PiOpenAIResponsesExecutor,
        pi_tool_sandbox_executor: PiToolSandboxExecutor,
        session_sandbox_manager: SessionSandboxManager,
        pi_sandbox_kernel_executor: PiSandboxKernelExecutor | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._execution_service = execution_service
        self._pi_openai_responses_executor = pi_openai_responses_executor
        self._pi_tool_sandbox_executor = pi_tool_sandbox_executor
        self._pi_sandbox_kernel_executor = pi_sandbox_kernel_executor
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

    @activity.defn(name=RUN_PROVIDER_CALL_ACTIVITY_NAME)
    async def run_provider_call(
        self,
        session_id: str,
        request: PiProviderCallRequest,
    ) -> PiProviderCallResult:
        """Execute one prepared provider/LLM request."""
        if request.kind == "compaction":
            result = await self._pi_openai_responses_executor.execute_prepared_compaction_request(
                session_id=session_id,
                compaction_request=PiPreparedCompactionRequest(
                    model_json=request.model_json,
                    context_json=request.context_json,
                    options_json=request.options_json,
                ),
            )
            return PiProviderCallResult(
                kind="raw_result", result_json=result.result_json
            )

        events = (
            await self._pi_openai_responses_executor.execute_prepared_provider_request(
                session_id=session_id,
                provider_request=PiPreparedProviderRequest(
                    model_json=request.model_json,
                    context_json=request.context_json,
                    options_json=request.options_json,
                ),
            )
        )
        return PiProviderCallResult(
            kind="assistant_message",
            message_json=_assistant_message_from_normalized_events(events),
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


def _assistant_message_from_normalized_events(
    events: tuple[PiNormalizedAssistantEvent, ...],
) -> dict[str, object]:
    message: dict[str, object] = {
        "role": "assistant",
        "content": [],
        "stopReason": "stop",
        "usage": {
            "inputTokens": 0,
            "outputTokens": 0,
            "totalTokens": 0,
            "cachedInputTokens": 0,
        },
    }
    content = message["content"]
    assert isinstance(content, list)
    for normalized in events:
        event = normalized.event_json
        event_type = event.get("type")
        content_index = event.get("contentIndex")
        if event_type == "text_start" and isinstance(content_index, int):
            _ensure_content_index(content, content_index, {"type": "text", "text": ""})
        elif event_type == "text_delta" and isinstance(content_index, int):
            block = _ensure_content_index(
                content, content_index, {"type": "text", "text": ""}
            )
            block["text"] = f"{block.get('text') or ''}{event.get('delta') or ''}"
        elif event_type == "thinking_start" and isinstance(content_index, int):
            _ensure_content_index(
                content, content_index, {"type": "thinking", "thinking": ""}
            )
        elif event_type == "thinking_delta" and isinstance(content_index, int):
            block = _ensure_content_index(
                content, content_index, {"type": "thinking", "thinking": ""}
            )
            block["thinking"] = (
                f"{block.get('thinking') or ''}{event.get('delta') or ''}"
            )
        elif event_type == "toolcall_start" and isinstance(content_index, int):
            _ensure_content_index(
                content,
                content_index,
                {
                    "type": "toolCall",
                    "id": event.get("id"),
                    "name": event.get("toolName"),
                    "arguments": {},
                    "partialJson": "",
                },
            )
        elif event_type == "toolcall_delta" and isinstance(content_index, int):
            block = _ensure_content_index(
                content, content_index, {"type": "toolCall", "partialJson": ""}
            )
            block["partialJson"] = (
                f"{block.get('partialJson') or ''}{event.get('delta') or ''}"
            )
        elif event_type == "toolcall_end" and isinstance(content_index, int):
            block = _ensure_content_index(
                content, content_index, {"type": "toolCall", "partialJson": ""}
            )
            import json

            try:
                block["arguments"] = json.loads(str(block.get("partialJson") or "{}"))
            except json.JSONDecodeError:
                block["arguments"] = {}
            block.pop("partialJson", None)
        elif event_type == "error":
            message["stopReason"] = event.get("reason") or "error"
            message["errorMessage"] = (
                event.get("errorMessage") or "Provider call failed."
            )
            message["usage"] = _normalize_usage(event.get("usage"))
        elif event_type == "done":
            message["stopReason"] = event.get("reason") or "stop"
            message["usage"] = _normalize_usage(event.get("usage"))
    return message


def _ensure_content_index(
    content: list[object], index: int, default: dict[str, object]
) -> dict[str, object]:
    while len(content) <= index:
        content.append({"type": "text", "text": ""})
    if not isinstance(content[index], dict) or content[index] == {
        "type": "text",
        "text": "",
    }:
        content[index] = dict(default)
    return content[index]


def _normalize_usage(usage: object) -> dict[str, int]:
    if not isinstance(usage, dict):
        return _zero_usage()

    cached_input_tokens = _coerce_int(
        usage.get("cachedInputTokens")
        or usage.get("cached_input_tokens")
        or usage.get("cacheRead")
    )
    cache_write_tokens = _coerce_int(
        usage.get("cacheWriteTokens")
        or usage.get("cache_write_tokens")
        or usage.get("cacheWrite")
    )
    uncached_input_tokens = _coerce_int(
        usage.get("inputTokens") or usage.get("input_tokens") or usage.get("input")
    )
    input_tokens = uncached_input_tokens + cached_input_tokens + cache_write_tokens
    output_tokens = _coerce_int(
        usage.get("outputTokens") or usage.get("output_tokens") or usage.get("output")
    )
    total_tokens = _coerce_int(usage.get("totalTokens") or usage.get("total_tokens"))
    if total_tokens == 0:
        total_tokens = input_tokens + output_tokens

    return {
        "inputTokens": input_tokens,
        "outputTokens": output_tokens,
        "totalTokens": total_tokens,
        "cachedInputTokens": cached_input_tokens,
    }


def _zero_usage() -> dict[str, int]:
    return {
        "inputTokens": 0,
        "outputTokens": 0,
        "totalTokens": 0,
        "cachedInputTokens": 0,
    }


def _coerce_int(value: object) -> int:
    return value if isinstance(value, int) else 0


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


def _require_string_or_empty(payload: dict[str, object], key: str) -> str:
    value = payload.get(key)
    if isinstance(value, str):
        return value
    raise RuntimeError(f"Expected string field {key!r} in PI tool execution context.")
