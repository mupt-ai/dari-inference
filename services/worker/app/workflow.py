"""Temporal workflow for durable session ownership and queued turn draining."""

from __future__ import annotations

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy

DEFAULT_IDLE_TIMEOUT_SECONDS = 1800
CLAIM_ACTIVITY_TIMEOUT = timedelta(seconds=30)
PREPARE_ACTIVITY_TIMEOUT = timedelta(seconds=30)
PI_ACTIVITY_TIMEOUT = timedelta(minutes=30)
PERSIST_ACTIVITY_TIMEOUT = timedelta(seconds=30)
CLOSE_ACTIVITY_TIMEOUT = timedelta(seconds=30)
PI_INITIALIZE_ACTIVITY_RETRY_POLICY = RetryPolicy(maximum_attempts=1)
PI_KERNEL_EXTERNALIZED_PATCH = "session-workflow-pi-kernel-externalized-v1"

with workflow.unsafe.imports_passed_through():
    from agent_host.application import (
        SESSION_WORKFLOW_NAME,
        SESSION_WORKFLOW_SHUTDOWN_SIGNAL,
        SESSION_WORKFLOW_STATE_QUERY,
        SESSION_WORKFLOW_WAKE_SIGNAL,
    )
    from agent_host.contracts import (
        ClaimedQueuedMessage,
        PiCompactionResult,
        PiCompletedToolCall,
        PiHostRuntimeState,
        PiNormalizedAssistantEvent,
        PiPreparedCompactionRequest,
        PiPreparedProviderRequest,
        PiSandboxSession,
        PiSessionExecutionState,
        PiToolExecutionRequest,
        PiTurnResumeState,
        PiWorkflowKernelInitializeResult,
        PiWorkflowKernelStepRequest,
        PiWorkflowKernelStepResult,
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
        INITIALIZE_PI_WORKFLOW_STATE_ACTIVITY_NAME,
        PERSIST_PI_KERNEL_PROGRESS_ACTIVITY_NAME,
        PREPARE_SESSION_EXECUTION_ACTIVITY_NAME,
        RUN_PI_COMPACTION_ACTIVITY_NAME,
        RUN_PI_LLM_CALL_ACTIVITY_NAME,
        RUN_PI_PROVIDER_CALL_ACTIVITY_NAME,
        RUN_PI_STEP_ACTIVITY_NAME,
        RUN_PI_TOOL_CALL_ACTIVITY_NAME,
        STEP_PI_WORKFLOW_STATE_ACTIVITY_NAME,
        SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME,
    )

_TEMPORAL_TYPE_HINT_IMPORTS = (
    PiCompactionResult,
    PiCompletedToolCall,
    PiHostRuntimeState,
    PiNormalizedAssistantEvent,
    PiPreparedCompactionRequest,
    PiPreparedProviderRequest,
    PiSandboxSession,
    PiSessionExecutionState,
    PiToolExecutionRequest,
    PiTurnResumeState,
    PiWorkflowKernelInitializeResult,
    PiWorkflowKernelStepRequest,
    PiWorkflowKernelStepResult,
)


@workflow.defn(name=SESSION_WORKFLOW_NAME)
class SessionWorkflow:
    """One durable workflow that owns one session's queued execution."""

    def __init__(self) -> None:
        self._session_id: str | None = None
        self._pi_kernel_task_queue: str | None = None
        self._use_externalized_pi_kernel: bool | None = None
        self._wake_count = 0
        self._shutdown_requested = False
        self._current_message_id: str | None = None
        self._processed_message_count = 0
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
        self._pi_kernel_task_queue = (
            input.pi_kernel_task_queue or "dari-pi-kernel-default"
        )
        self._use_externalized_pi_kernel = workflow.patched(
            PI_KERNEL_EXTERNALIZED_PATCH
        )
        idle_timeout = timedelta(
            seconds=input.idle_timeout_seconds or DEFAULT_IDLE_TIMEOUT_SECONDS
        )
        observed_wake_count = self._wake_count
        if observed_wake_count > 0:
            observed_wake_count -= 1

        while True:
            if self._shutdown_requested:
                await self._close_or_suspend_pi_runtime()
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
                    await self._close_or_suspend_pi_runtime()
                    return "idle_timeout"

                if self._shutdown_requested:
                    await self._close_or_suspend_pi_runtime()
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
        if self._using_externalized_pi_kernel():
            return await self._run_externalized_kernel_turn(
                session_id=session_id,
                message_id=message_id,
            )
        return await self._run_legacy_turn(session_id=session_id, message_id=message_id)

    async def _run_externalized_kernel_turn(
        self,
        *,
        session_id: str,
        message_id: str,
    ) -> SessionTurnResult:
        assert self._pi_kernel_task_queue is not None

        try:
            prepared = await workflow.execute_activity(
                PREPARE_SESSION_EXECUTION_ACTIVITY_NAME,
                args=[session_id, message_id],
                result_type=PreparedSessionExecution,
                start_to_close_timeout=PREPARE_ACTIVITY_TIMEOUT,
            )
            initialized = await workflow.execute_activity(
                INITIALIZE_PI_WORKFLOW_STATE_ACTIVITY_NAME,
                args=[prepared],
                result_type=PiWorkflowKernelInitializeResult,
                task_queue=self._pi_kernel_task_queue,
                start_to_close_timeout=PI_ACTIVITY_TIMEOUT,
                retry_policy=PI_INITIALIZE_ACTIVITY_RETRY_POLICY,
            )
            kernel_state = initialized.state
            next_command = initialized.next_command_json
            pending_tool_execution_requests: tuple[PiToolExecutionRequest, ...] = ()
            await self._persist_kernel_progress(
                session_id=session_id,
                message_id=message_id,
                snapshot_ref=kernel_state.snapshot_ref,
                events=(),
            )

            while True:
                step_result = await workflow.execute_activity(
                    STEP_PI_WORKFLOW_STATE_ACTIVITY_NAME,
                    PiWorkflowKernelStepRequest(
                        state=kernel_state,
                        command_json=next_command,
                    ),
                    result_type=PiWorkflowKernelStepResult,
                    task_queue=self._pi_kernel_task_queue,
                    start_to_close_timeout=PI_ACTIVITY_TIMEOUT,
                )
                kernel_state = step_result.state
                if step_result.tool_execution_requests:
                    pending_tool_execution_requests = (
                        step_result.tool_execution_requests
                    )
                elif step_result.next_action != "complete_tool_call":
                    pending_tool_execution_requests = ()
                await self._persist_kernel_progress(
                    session_id=session_id,
                    message_id=message_id,
                    snapshot_ref=kernel_state.snapshot_ref,
                    events=step_result.events,
                )

                match step_result.next_action:
                    case "prepare_prompt":
                        next_command = {"type": "prepare_prompt"}
                    case "run_assistant_turn":
                        next_command = {"type": "run_assistant_turn"}
                    case "prepare_tool_calls":
                        next_command = {"type": "prepare_tool_calls"}
                    case "finalize_turn":
                        next_command = {"type": "finalize_turn"}
                    case "run_post_turn_effects":
                        next_command = {"type": "run_post_turn_effects"}
                    case "prepare_compaction":
                        next_command = {"type": "prepare_compaction"}
                    case "complete_provider_response":
                        next_command = await self._complete_provider_response(
                            session_id=session_id,
                            request=step_result.prepared_provider_request,
                        )
                    case "complete_tool_call":
                        (
                            next_command,
                            pending_tool_execution_requests,
                        ) = await self._complete_tool_call(
                            prepared=prepared,
                            requests=pending_tool_execution_requests,
                        )
                    case "complete_compaction":
                        next_command = await self._complete_compaction(
                            session_id=session_id,
                            request=step_result.prepared_compaction_request,
                        )
                    case "completed" | "failed":
                        if step_result.terminal_turn_result is None:
                            raise RuntimeError(
                                "PI workflow reached a terminal action without a terminal result."
                            )
                        return step_result.terminal_turn_result
                    case _:
                        raise RuntimeError(
                            f"Unsupported PI workflow next action {step_result.next_action!r}."
                        )
        except Exception as exc:
            await self._suspend_session_sandbox_if_present()
            return SessionTurnResult(
                status="failed",
                output={"error": {"message": str(exc)}},
            )

    async def _run_legacy_turn(
        self,
        *,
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

    async def _persist_kernel_progress(
        self,
        *,
        session_id: str,
        message_id: str,
        snapshot_ref,
        events,
    ) -> None:
        await workflow.execute_activity(
            PERSIST_PI_KERNEL_PROGRESS_ACTIVITY_NAME,
            args=[session_id, message_id, snapshot_ref, events],
            start_to_close_timeout=PERSIST_ACTIVITY_TIMEOUT,
        )

    async def _complete_provider_response(
        self,
        *,
        session_id: str,
        request: PiPreparedProviderRequest | None,
    ) -> dict[str, object]:
        if request is None:
            raise RuntimeError(
                "PI workflow is awaiting a provider response with no prepared request."
            )
        events = await workflow.execute_activity(
            RUN_PI_PROVIDER_CALL_ACTIVITY_NAME,
            args=[session_id, request],
            result_type=tuple[PiNormalizedAssistantEvent, ...],
            start_to_close_timeout=PI_ACTIVITY_TIMEOUT,
        )
        return {
            "type": "complete_provider_response",
            "events": [event.event_json for event in events],
        }

    async def _complete_tool_call(
        self,
        *,
        prepared: PreparedSessionExecution,
        requests: tuple[PiToolExecutionRequest, ...],
    ) -> tuple[dict[str, object], tuple[PiToolExecutionRequest, ...]]:
        if not requests:
            raise RuntimeError(
                "PI workflow is awaiting a tool result with no prepared request."
            )
        completed = await workflow.execute_activity(
            RUN_PI_TOOL_CALL_ACTIVITY_NAME,
            args=[prepared, requests[0]],
            result_type=PiCompletedToolCall,
            start_to_close_timeout=PI_ACTIVITY_TIMEOUT,
        )
        return (
            {
                "type": "complete_tool_call",
                "toolCallId": completed.tool_call_id,
                "result": completed.result,
                "isError": completed.is_error,
            },
            requests[1:],
        )

    async def _complete_compaction(
        self,
        *,
        session_id: str,
        request: PiPreparedCompactionRequest | None,
    ) -> dict[str, object]:
        if request is None:
            raise RuntimeError(
                "PI workflow is awaiting a compaction result with no prepared request."
            )
        result = await workflow.execute_activity(
            RUN_PI_COMPACTION_ACTIVITY_NAME,
            args=[session_id, request],
            result_type=PiCompactionResult,
            start_to_close_timeout=PI_ACTIVITY_TIMEOUT,
        )
        return {
            "type": "complete_compaction",
            "result": result.result_json,
        }

    def _remember_pi_sandbox_session(self, state: PiSessionExecutionState) -> None:
        host_runtime_state = state.host_runtime_state
        self._pi_sandbox_session = PiSandboxSession(
            session_sandbox_id=host_runtime_state.session_sandbox_id,
        )

    def _using_externalized_pi_kernel(self) -> bool:
        if self._use_externalized_pi_kernel is None:
            raise RuntimeError("PI workflow patch state was not initialized.")
        return self._use_externalized_pi_kernel

    async def _close_or_suspend_pi_runtime(self) -> None:
        if self._using_externalized_pi_kernel():
            await self._suspend_session_sandbox_if_present()
            return
        await self._close_pi_session_if_needed()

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

    async def _suspend_session_sandbox_if_present(self) -> None:
        if self._session_id is None:
            return
        try:
            await workflow.execute_activity(
                SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME,
                self._session_id,
                start_to_close_timeout=PERSIST_ACTIVITY_TIMEOUT,
            )
        except Exception:
            return
