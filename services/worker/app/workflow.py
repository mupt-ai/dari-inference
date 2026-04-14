"""Temporal workflow for durable session ownership and queued turn draining."""

from __future__ import annotations

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy

DEFAULT_IDLE_TIMEOUT_SECONDS = 1800
CLAIM_ACTIVITY_TIMEOUT = timedelta(seconds=30)
PREPARE_ACTIVITY_TIMEOUT = timedelta(seconds=30)
PI_ACTIVITY_TIMEOUT = timedelta(minutes=30)
CLOSE_ACTIVITY_TIMEOUT = timedelta(seconds=30)
PI_INITIALIZE_ACTIVITY_RETRY_POLICY = RetryPolicy(maximum_attempts=1)

with workflow.unsafe.imports_passed_through():
    from agent_host.application import (
        SESSION_WORKFLOW_NAME,
        SESSION_WORKFLOW_SHUTDOWN_SIGNAL,
        SESSION_WORKFLOW_STATE_QUERY,
        SESSION_WORKFLOW_WAKE_SIGNAL,
    )
    from agent_host.contracts import (
        ClaimedQueuedMessage,
        PiHostRuntimeState,
        PiNormalizedAssistantEvent,
        PiPreparedProviderRequest,
        PiSandboxSession,
        PiSessionExecutionState,
        PiTurnResumeState,
        PiToolExecutionRequest,
        PreparedSessionExecution,
        SessionTurnResult,
        SessionWorkflowInput,
        SessionWorkflowState,
        SessionWorkflowWakeSignal,
    )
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

_TEMPORAL_TYPE_HINT_IMPORTS = (
    PiHostRuntimeState,
    PiNormalizedAssistantEvent,
    PiPreparedProviderRequest,
    PiToolExecutionRequest,
    PiTurnResumeState,
)


@workflow.defn(name=SESSION_WORKFLOW_NAME)
class SessionWorkflow:
    """One durable workflow that owns one session's queued execution."""

    def __init__(self) -> None:
        self._session_id: str | None = None
        self._wake_count = 0
        self._shutdown_requested = False
        self._current_message_id: str | None = None
        self._processed_message_count = 0
        # Reconnect/cleanup handle for the current sandbox only. The actual PI
        # turn state stays on `PiSessionExecutionState.pi_turn_state`.
        self._pi_sandbox_session: PiSandboxSession | None = None

    @workflow.signal(name=SESSION_WORKFLOW_WAKE_SIGNAL)
    def wake(self, signal: SessionWorkflowWakeSignal) -> None:
        """Record that new work has arrived for this workflow."""
        del signal
        self._wake_count += 1

    @workflow.signal(name=SESSION_WORKFLOW_SHUTDOWN_SIGNAL)
    def shutdown(self) -> None:
        """Terminate the workflow immediately after the current task boundary."""
        self._shutdown_requested = True

    @workflow.query(name=SESSION_WORKFLOW_STATE_QUERY)
    def get_state(self) -> SessionWorkflowState:
        """Expose current workflow state for tests and observability."""
        return SessionWorkflowState(
            session_id=self._session_id,
            wake_count=self._wake_count,
            shutdown_requested=self._shutdown_requested,
            current_message_id=self._current_message_id,
            processed_message_count=self._processed_message_count,
        )

    @workflow.run
    async def run(self, input: SessionWorkflowInput) -> str:
        """Drain queued messages on wake, then return to idle waiting."""
        self._session_id = input.session_id
        idle_timeout = timedelta(
            seconds=input.idle_timeout_seconds or DEFAULT_IDLE_TIMEOUT_SECONDS
        )
        observed_wake_count = self._wake_count
        if observed_wake_count > 0:
            observed_wake_count -= 1

        while True:
            if self._shutdown_requested:
                await self._close_pi_session_if_needed()
                return "shutdown"

            if self._wake_count == observed_wake_count:
                try:
                    await workflow.wait_condition(
                        lambda: (
                            self._shutdown_requested
                            or self._wake_count != observed_wake_count
                        ),
                        timeout=idle_timeout,
                    )
                except TimeoutError:
                    await self._close_pi_session_if_needed()
                    return "idle_timeout"

                if self._shutdown_requested:
                    await self._close_pi_session_if_needed()
                    return "shutdown"

            observed_wake_count = self._wake_count
            await self._drain_queued_messages()

    async def _drain_queued_messages(self) -> None:
        assert self._session_id is not None

        while not self._shutdown_requested:
            message = await workflow.execute_activity(
                CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
                self._session_id,
                result_type=ClaimedQueuedMessage,
                start_to_close_timeout=CLAIM_ACTIVITY_TIMEOUT,
            )
            if message is None:
                return

            self._current_message_id = message.message_id
            result = await self._run_one_turn(message.session_id, message.message_id)
            await workflow.execute_activity(
                COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME,
                args=[message.session_id, message.message_id, result],
                start_to_close_timeout=CLAIM_ACTIVITY_TIMEOUT,
            )
            self._processed_message_count += 1
            self._current_message_id = None

    async def _run_one_turn(
        self,
        session_id: str,
        message_id: str,
    ) -> SessionTurnResult:
        initialized_sandbox = False
        try:
            prepared = await workflow.execute_activity(
                PREPARE_SESSION_EXECUTION_ACTIVITY_NAME,
                args=[session_id, message_id],
                result_type=PreparedSessionExecution,
                start_to_close_timeout=PREPARE_ACTIVITY_TIMEOUT,
            )
            state = await workflow.execute_activity(
                INITIALIZE_PI_SESSION_EXECUTION_ACTIVITY_NAME,
                args=[prepared],
                result_type=PiSessionExecutionState,
                start_to_close_timeout=PI_ACTIVITY_TIMEOUT,
                retry_policy=PI_INITIALIZE_ACTIVITY_RETRY_POLICY,
            )
            self._remember_pi_sandbox_session(state)
            initialized_sandbox = True
            while state.terminal_turn_result is None:
                pi_turn_state = state.pi_turn_state
                command_type = pi_turn_state.pi_next_command_json.get("type")
                if (
                    command_type == "complete_provider_response"
                    and not pi_turn_state.pending_provider_response_events
                ):
                    if pi_turn_state.pending_provider_request is None:
                        raise RuntimeError(
                            "Pi session is awaiting a provider response with no pending request."
                        )
                    state = await workflow.execute_activity(
                        RUN_PI_LLM_CALL_ACTIVITY_NAME,
                        state,
                        result_type=PiSessionExecutionState,
                        start_to_close_timeout=PI_ACTIVITY_TIMEOUT,
                    )
                    self._remember_pi_sandbox_session(state)
                    continue

                if (
                    command_type == "complete_tool_call"
                    and "result" not in pi_turn_state.pi_next_command_json
                ):
                    if not pi_turn_state.pending_tool_execution_requests:
                        raise RuntimeError(
                            "Pi session is awaiting a tool result with no pending request."
                        )
                    state = await workflow.execute_activity(
                        RUN_PI_TOOL_CALL_ACTIVITY_NAME,
                        state,
                        result_type=PiSessionExecutionState,
                        start_to_close_timeout=PI_ACTIVITY_TIMEOUT,
                    )
                    self._remember_pi_sandbox_session(state)
                    continue

                state = await workflow.execute_activity(
                    RUN_PI_STEP_ACTIVITY_NAME,
                    state,
                    result_type=PiSessionExecutionState,
                    start_to_close_timeout=PI_ACTIVITY_TIMEOUT,
                )
                self._remember_pi_sandbox_session(state)

            return state.terminal_turn_result
        except Exception as exc:
            if initialized_sandbox:
                await self._close_pi_session_if_needed()
            return SessionTurnResult(
                status="failed",
                output={"error": {"message": str(exc)}},
            )

    def _remember_pi_sandbox_session(self, state: PiSessionExecutionState) -> None:
        # Keep only the sandbox reconnect handle in workflow memory. PI-owned
        # resume state remains inside the Temporal activity payload.
        host_runtime_state = state.host_runtime_state
        self._pi_sandbox_session = PiSandboxSession(
            session_sandbox_id=host_runtime_state.session_sandbox_id,
        )

    async def _close_pi_session_if_needed(self) -> None:
        if self._pi_sandbox_session is None:
            return

        sandbox_session = self._pi_sandbox_session
        self._pi_sandbox_session = None
        try:
            await workflow.execute_activity(
                CLOSE_PI_SESSION_EXECUTION_ACTIVITY_NAME,
                sandbox_session,
                start_to_close_timeout=CLOSE_ACTIVITY_TIMEOUT,
            )
        except Exception:
            return
