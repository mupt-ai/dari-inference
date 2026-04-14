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
    PiSandboxSession,
    PiSessionExecutionState,
    PiToolExecutionRequest,
    PiWorkflowSnapshotRef,
    PreparedSessionExecution,
    SessionTurnEvent,
    SessionTurnResult,
)
from agent_host.db import SessionSandbox
from agent_host.execution import (
    PiOpenAIResponsesExecutor,
    PiSessionRunner,
    PiToolSandboxExecutor,
)
from agent_host.execution.session_sandboxes import SessionSandboxManager
from app.activity_names import (
    CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
    CLOSE_PI_SESSION_EXECUTION_ACTIVITY_NAME,
    COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME,
    INITIALIZE_PI_SESSION_EXECUTION_ACTIVITY_NAME,
    PERSIST_PI_KERNEL_PROGRESS_ACTIVITY_NAME,
    PREPARE_SESSION_EXECUTION_ACTIVITY_NAME,
    RUN_PI_COMPACTION_ACTIVITY_NAME,
    RUN_PI_LLM_CALL_ACTIVITY_NAME,
    RUN_PI_PROVIDER_CALL_ACTIVITY_NAME,
    RUN_PI_STEP_ACTIVITY_NAME,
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
        pi_session_runner: PiSessionRunner | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._execution_service = execution_service
        self._pi_openai_responses_executor = pi_openai_responses_executor
        self._pi_tool_sandbox_executor = pi_tool_sandbox_executor
        self._session_sandbox_manager = session_sandbox_manager
        self._pi_session_runner = pi_session_runner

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

    @activity.defn(name=INITIALIZE_PI_SESSION_EXECUTION_ACTIVITY_NAME)
    async def initialize_pi_session_execution(
        self,
        prepared: PreparedSessionExecution,
    ) -> PiSessionExecutionState:
        """Initialize one Pi managed session execution for legacy workflows."""
        runtime_state = await self._execution_service.load_pi_runtime_state(
            prepared.session_id
        )
        boundary = await self._require_pi_session_runner().initialize_execution(
            prepared,
            session_file_text=runtime_state.session_file_text,
        )
        await self._execution_service.persist_pi_boundary(
            session_id=prepared.session_id,
            message_id=prepared.message_id,
            session_file_text=boundary.session_file_text,
            events=boundary.events,
        )
        return boundary.state

    @activity.defn(name=RUN_PI_STEP_ACTIVITY_NAME)
    async def run_pi_step(
        self,
        state: PiSessionExecutionState,
    ) -> PiSessionExecutionState:
        """Advance one legacy non-tool Pi boundary."""
        runtime_state = await self._execution_service.load_pi_runtime_state(
            state.session_id
        )
        boundary = await self._require_pi_session_runner().run_step(
            state,
            session_file_text=runtime_state.session_file_text,
        )
        await self._execution_service.persist_pi_boundary(
            session_id=state.session_id,
            message_id=state.message_id,
            session_file_text=boundary.session_file_text,
            events=boundary.events,
        )
        return boundary.state

    @activity.defn(name=RUN_PI_LLM_CALL_ACTIVITY_NAME)
    async def run_pi_llm_call(
        self,
        state: PiSessionExecutionState,
    ) -> PiSessionExecutionState:
        """Execute one prepared PI provider request for legacy workflows."""
        return await self._pi_openai_responses_executor.complete_provider_response(
            state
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
        prepared_or_state: PreparedSessionExecution | PiSessionExecutionState,
        request: PiToolExecutionRequest | None = None,
    ) -> PiCompletedToolCall | PiSessionExecutionState:
        """Execute one Pi tool call for either kernel or legacy workflows."""
        if isinstance(prepared_or_state, PiSessionExecutionState):
            if request is not None:
                raise RuntimeError(
                    "Legacy PI tool execution does not accept an explicit request."
                )
            runtime_state = await self._execution_service.load_pi_runtime_state(
                prepared_or_state.session_id
            )
            boundary = await self._require_pi_session_runner().execute_tool_call(
                prepared_or_state,
                session_file_text=runtime_state.session_file_text,
            )
            await self._execution_service.persist_pi_boundary(
                session_id=prepared_or_state.session_id,
                message_id=prepared_or_state.message_id,
                session_file_text=boundary.session_file_text,
                events=boundary.events,
            )
            return boundary.state

        if request is None:
            raise RuntimeError(
                "PI kernel tool execution requires an explicit tool request."
            )
        return await self._pi_tool_sandbox_executor.execute_tool_call(
            prepared=prepared_or_state,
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

    @activity.defn(name=CLOSE_PI_SESSION_EXECUTION_ACTIVITY_NAME)
    async def close_pi_session_execution(
        self,
        sandbox_session: PiSandboxSession,
    ) -> None:
        """Close one active Pi sandbox session for legacy workflows."""
        await self._require_pi_session_runner().close_execution(sandbox_session)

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

    def _require_pi_session_runner(self) -> PiSessionRunner:
        if self._pi_session_runner is None:
            raise RuntimeError("Legacy PI session runner is not configured.")
        return self._pi_session_runner
