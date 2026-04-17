"""Temporal workflow for durable session ownership and queued turn draining."""

from __future__ import annotations

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy

DEFAULT_IDLE_TIMEOUT_SECONDS = 86_400
DEFAULT_CONTINUE_AS_NEW_AFTER_MESSAGES = 100
CLAIM_ACTIVITY_TIMEOUT = timedelta(seconds=30)
PREPARE_ACTIVITY_TIMEOUT = timedelta(seconds=30)
PI_ACTIVITY_TIMEOUT = timedelta(minutes=30)
PERSIST_ACTIVITY_TIMEOUT = timedelta(seconds=30)
DB_ACTIVITY_RETRY_POLICY = RetryPolicy(
    initial_interval=timedelta(seconds=1),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(seconds=10),
    maximum_attempts=5,
)
SANDBOX_LIFECYCLE_ACTIVITY_RETRY_POLICY = RetryPolicy(
    initial_interval=timedelta(seconds=2),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(seconds=30),
    maximum_attempts=3,
)
PI_KERNEL_ACTIVITY_RETRY_POLICY = RetryPolicy(
    initial_interval=timedelta(seconds=2),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(seconds=30),
    maximum_attempts=3,
)
# Provider requests, compaction calls, and tool execution can create duplicate
# external side effects or duplicate costs if Temporal retries them automatically.
SINGLE_ATTEMPT_ACTIVITY_RETRY_POLICY = RetryPolicy(maximum_attempts=1)

_DIRECT_COMMAND_ACTIONS = frozenset(
    {
        "prepare_prompt",
        "run_assistant_turn",
        "prepare_tool_calls",
        "finalize_turn",
        "run_post_turn_effects",
        "prepare_compaction",
    }
)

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
        PiNormalizedAssistantEvent,
        PiPreparedCompactionRequest,
        PiPreparedProviderRequest,
        PiToolExecutionContext,
        PiToolExecutionRequest,
        PiWorkflowKernelInitializeRequest,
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
        COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME,
        INITIALIZE_PI_WORKFLOW_STATE_ACTIVITY_NAME,
        PERSIST_PI_KERNEL_PROGRESS_ACTIVITY_NAME,
        PREPARE_SESSION_EXECUTION_ACTIVITY_NAME,
        PROVISION_SESSION_SANDBOX_ACTIVITY_NAME,
        RUN_PI_COMPACTION_ACTIVITY_NAME,
        RUN_PI_PROVIDER_CALL_ACTIVITY_NAME,
        RUN_PI_TOOL_CALL_ACTIVITY_NAME,
        STEP_PI_WORKFLOW_STATE_ACTIVITY_NAME,
        SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME,
    )

_TEMPORAL_TYPE_HINT_IMPORTS = (
    PiCompactionResult,
    PiCompletedToolCall,
    PiNormalizedAssistantEvent,
    PiPreparedCompactionRequest,
    PiPreparedProviderRequest,
    PiToolExecutionContext,
    PiToolExecutionRequest,
    PiWorkflowKernelInitializeRequest,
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
        self._wake_count = 0
        self._shutdown_requested = False
        self._current_message_id: str | None = None
        self._processed_message_count = 0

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
        idle_timeout_seconds = (
            input.idle_timeout_seconds or DEFAULT_IDLE_TIMEOUT_SECONDS
        )
        idle_timeout = timedelta(seconds=idle_timeout_seconds)
        continue_as_new_after_messages = (
            input.continue_as_new_after_messages
            or DEFAULT_CONTINUE_AS_NEW_AFTER_MESSAGES
        )
        observed_wake_count = self._wake_count
        if observed_wake_count > 0:
            observed_wake_count -= 1

        while True:
            if self._shutdown_requested:
                await self._suspend_session_sandbox_if_present()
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
                    await self._suspend_session_sandbox_if_present()
                    return "idle_timeout"

                if self._shutdown_requested:
                    await self._suspend_session_sandbox_if_present()
                    return "shutdown"

            observed_wake_count = self._wake_count
            await self._drain_queued_messages()

            if self._processed_message_count >= continue_as_new_after_messages:
                workflow.continue_as_new(
                    SessionWorkflowInput(
                        session_id=self._session_id,
                        idle_timeout_seconds=idle_timeout_seconds,
                        pi_kernel_task_queue=self._pi_kernel_task_queue,
                        continue_as_new_after_messages=(
                            continue_as_new_after_messages
                        ),
                    )
                )

    async def _drain_queued_messages(self) -> None:
        assert self._session_id is not None

        while not self._shutdown_requested:
            message = await workflow.execute_activity(
                CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
                self._session_id,
                result_type=ClaimedQueuedMessage,
                start_to_close_timeout=CLAIM_ACTIVITY_TIMEOUT,
                retry_policy=DB_ACTIVITY_RETRY_POLICY,
            )
            if message is None:
                return

            self._current_message_id = message.message_id
            result = await self._run_externalized_kernel_turn(
                session_id=message.session_id,
                message_id=message.message_id,
            )
            await workflow.execute_activity(
                COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME,
                args=[message.session_id, message.message_id, result],
                start_to_close_timeout=CLAIM_ACTIVITY_TIMEOUT,
                retry_policy=DB_ACTIVITY_RETRY_POLICY,
            )
            self._processed_message_count += 1
            self._current_message_id = None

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
                retry_policy=DB_ACTIVITY_RETRY_POLICY,
            )
            prepared = await workflow.execute_activity(
                PROVISION_SESSION_SANDBOX_ACTIVITY_NAME,
                args=[prepared],
                result_type=PreparedSessionExecution,
                start_to_close_timeout=PI_ACTIVITY_TIMEOUT,
                retry_policy=SANDBOX_LIFECYCLE_ACTIVITY_RETRY_POLICY,
            )
            initialized = await workflow.execute_activity(
                INITIALIZE_PI_WORKFLOW_STATE_ACTIVITY_NAME,
                args=[prepared.as_kernel_initialize_request()],
                result_type=PiWorkflowKernelInitializeResult,
                task_queue=self._pi_kernel_task_queue,
                start_to_close_timeout=PI_ACTIVITY_TIMEOUT,
                retry_policy=PI_KERNEL_ACTIVITY_RETRY_POLICY,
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
                    retry_policy=PI_KERNEL_ACTIVITY_RETRY_POLICY,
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

                next_action = step_result.next_action
                if next_action in _DIRECT_COMMAND_ACTIONS:
                    next_command = {"type": next_action}
                    continue

                match next_action:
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
                            f"Unsupported PI workflow next action {next_action!r}."
                        )
        except Exception as exc:
            await self._suspend_session_sandbox_if_present()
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
            retry_policy=DB_ACTIVITY_RETRY_POLICY,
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
            retry_policy=SINGLE_ATTEMPT_ACTIVITY_RETRY_POLICY,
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
            retry_policy=SINGLE_ATTEMPT_ACTIVITY_RETRY_POLICY,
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
            retry_policy=SINGLE_ATTEMPT_ACTIVITY_RETRY_POLICY,
        )
        return {
            "type": "complete_compaction",
            "result": result.result_json,
        }

    async def _suspend_session_sandbox_if_present(self) -> None:
        if self._session_id is None:
            return
        try:
            await workflow.execute_activity(
                SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME,
                self._session_id,
                start_to_close_timeout=PERSIST_ACTIVITY_TIMEOUT,
                retry_policy=SANDBOX_LIFECYCLE_ACTIVITY_RETRY_POLICY,
            )
        except Exception:
            return
