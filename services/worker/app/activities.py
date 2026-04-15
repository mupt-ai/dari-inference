"""Temporal activities for managed session execution."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from temporalio import activity

from agent_host.application import SessionExecutionService
from agent_host.contracts import (
    ClaimedQueuedMessage,
    MessageResponse,
    PiCompactionResult,
    PiCompletedToolCall,
    PiNormalizedAssistantEvent,
    PiPreparedCompactionRequest,
    PiPreparedProviderRequest,
    PiToolExecutionContext,
    PiToolExecutionRequest,
    PiWorkflowSnapshotRef,
    PreparedSessionExecution,
    SessionTurnEvent,
    SessionTurnResult,
)
from agent_host.db import SessionSandbox
from agent_host.execution import (
    PiOpenAIResponsesExecutor,
    PiToolSandboxExecutor,
    SessionSandboxManager,
)
from app.activity_names import (
    CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
    COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME,
    PERSIST_PI_KERNEL_PROGRESS_ACTIVITY_NAME,
    PREPARE_SESSION_EXECUTION_ACTIVITY_NAME,
    PROVISION_SESSION_SANDBOX_ACTIVITY_NAME,
    RUN_PI_COMPACTION_ACTIVITY_NAME,
    RUN_PI_PROVIDER_CALL_ACTIVITY_NAME,
    RUN_PI_TOOL_CALL_ACTIVITY_NAME,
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
    ) -> None:
        self._session_factory = session_factory
        self._execution_service = execution_service
        self._pi_openai_responses_executor = pi_openai_responses_executor
        self._pi_tool_sandbox_executor = pi_tool_sandbox_executor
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
    ) -> PreparedSessionExecution:
        """Load the pinned session/version refs for one claimed message."""
        return await self._execution_service.prepare_session_execution(
            session_id=session_id,
            message_id=message_id,
        )

    @activity.defn(name=PROVISION_SESSION_SANDBOX_ACTIVITY_NAME)
    async def provision_session_sandbox(
        self,
        prepared: PreparedSessionExecution,
    ) -> PreparedSessionExecution:
        """Provision or reconnect the sandbox for one prepared session turn."""
        acquisition = await self._pi_tool_sandbox_executor.acquire_session_sandbox(
            prepared=prepared
        )
        return prepared.with_session_sandbox_id(acquisition.session_sandbox_id)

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

    @activity.defn(name=RUN_PI_PROVIDER_CALL_ACTIVITY_NAME)
    async def run_pi_provider_call(
        self,
        session_id: str,
        request: PiPreparedProviderRequest,
    ) -> tuple[PiNormalizedAssistantEvent, ...]:
        """Execute one prepared PI provider request."""
        return (
            await self._pi_openai_responses_executor.execute_prepared_provider_request(
                session_id=session_id,
                provider_request=request,
            )
        )

    @activity.defn(name=RUN_PI_COMPACTION_ACTIVITY_NAME)
    async def run_pi_compaction(
        self,
        session_id: str,
        request: PiPreparedCompactionRequest,
    ) -> PiCompactionResult:
        """Execute one prepared PI compaction request."""
        return await self._pi_openai_responses_executor.execute_prepared_compaction_request(
            session_id=session_id,
            compaction_request=request,
        )

    @activity.defn(name=RUN_PI_TOOL_CALL_ACTIVITY_NAME)
    async def run_pi_tool_call(
        self,
        tool_context: PiToolExecutionContext,
        request: PiToolExecutionRequest,
    ) -> PiCompletedToolCall:
        """Execute one prepared PI tool call against the session sandbox."""
        if isinstance(tool_context, PreparedSessionExecution):
            return await self._pi_tool_sandbox_executor.execute_tool_call(
                prepared=tool_context,
                request=request,
            )
        resolved_tool_context = _coerce_tool_execution_context(tool_context)
        return await self._pi_tool_sandbox_executor.execute_tool_call(
            tool_context=resolved_tool_context,
            request=request,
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

        if session_sandbox_id is None:
            return
        await self._session_sandbox_manager.suspend_session_sandbox(session_sandbox_id)

    @activity.defn(name=COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME)
    async def complete_processed_message(
        self,
        session_id: str,
        message_id: str,
        result: SessionTurnResult,
    ) -> MessageResponse:
        """Persist the terminal state for one claimed message."""
        return await self._execution_service.complete_processed_message(
            session_id=session_id,
            message_id=message_id,
            result=result,
        )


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
            execution_backend_id=_optional_string(payload, "execution_backend_id"),
            session_sandbox_id=_optional_string(payload, "session_sandbox_id"),
        )
    raise RuntimeError("Unexpected PI tool execution context payload.")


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
