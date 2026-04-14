"""Temporal activities for managed session execution."""

from __future__ import annotations

from temporalio import activity

from agent_host.application import SessionExecutionService
from agent_host.contracts import (
    ClaimedQueuedMessage,
    MessageResponse,
    PiSandboxSession,
    PiSessionExecutionState,
    PreparedSessionExecution,
    SessionTurnResult,
)
from agent_host.execution import PiOpenAIResponsesExecutor, PiSessionRunner
from app.activity_names import (
    CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
    CLOSE_PI_SESSION_EXECUTION_ACTIVITY_NAME,
    COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME,
    INITIALIZE_PI_SESSION_EXECUTION_ACTIVITY_NAME,
    PREPARE_SESSION_EXECUTION_ACTIVITY_NAME,
    RUN_PI_LLM_CALL_ACTIVITY_NAME,
    RUN_PI_STEP_ACTIVITY_NAME,
    RUN_PI_TOOL_CALL_ACTIVITY_NAME,
)


class SessionWorkflowActivities:
    """DB-backed activity implementations for one session workflow."""

    def __init__(
        self,
        *,
        execution_service: SessionExecutionService,
        pi_openai_responses_executor: PiOpenAIResponsesExecutor,
        pi_session_runner: PiSessionRunner,
    ) -> None:
        self._execution_service = execution_service
        self._pi_openai_responses_executor = pi_openai_responses_executor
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
        sandbox_session: PiSandboxSession | None = None,
    ) -> PiSessionExecutionState:
        """Initialize one Pi managed session execution."""
        runtime_state = await self._execution_service.load_pi_runtime_state(
            prepared.session_id
        )
        boundary = await self._pi_session_runner.initialize_execution(
            prepared,
            sandbox_session=sandbox_session,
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
        """Advance one non-tool Pi boundary."""
        runtime_state = await self._execution_service.load_pi_runtime_state(
            state.session_id
        )
        boundary = await self._pi_session_runner.run_step(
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
        """Execute one prepared PI provider request outside the Node runtime."""
        return await self._pi_openai_responses_executor.complete_provider_response(
            state
        )

    @activity.defn(name=RUN_PI_TOOL_CALL_ACTIVITY_NAME)
    async def run_pi_tool_call(
        self,
        state: PiSessionExecutionState,
    ) -> PiSessionExecutionState:
        """Execute one Pi tool call outside the Pi step loop."""
        runtime_state = await self._execution_service.load_pi_runtime_state(
            state.session_id
        )
        boundary = await self._pi_session_runner.execute_tool_call(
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

    @activity.defn(name=CLOSE_PI_SESSION_EXECUTION_ACTIVITY_NAME)
    async def close_pi_session_execution(
        self,
        sandbox_session: PiSandboxSession,
    ) -> None:
        """Close one active Pi sandbox session."""
        await self._pi_session_runner.close_execution(sandbox_session)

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
