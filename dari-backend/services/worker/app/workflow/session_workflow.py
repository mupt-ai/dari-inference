"""Temporal workflow for durable session ownership and queued turn draining."""

from __future__ import annotations

from datetime import timedelta

from temporalio import workflow
from temporalio.exceptions import ActivityError, ApplicationError

DEFAULT_CONTINUE_AS_NEW_AFTER_MESSAGES = 100

with workflow.unsafe.imports_passed_through():
    from agent_host.application import (
        SESSION_WORKFLOW_EXTERNAL_TOOL_RESULT_SIGNAL,
        SESSION_WORKFLOW_NAME,
        SESSION_WORKFLOW_SHUTDOWN_SIGNAL,
        SESSION_WORKFLOW_STATE_QUERY,
        SESSION_WORKFLOW_WAKE_SIGNAL,
    )
    from agent_host.contracts import (
        DEFAULT_SESSION_IDLE_TIMEOUT_SECONDS,
        ExternalToolResultSignal,
        SessionTurnResult,
        SessionWorkflowInput,
        SessionWorkflowState,
        SessionWorkflowWakeSignal,
    )
    from app.workflow.activities.client import SessionWorkflowActivityClient
    from app.workflow.turn.errors import extract_failure_error, is_non_retryable_failure
    from app.workflow.turn.runner import RuntimeTurnRunner


@workflow.defn(name=SESSION_WORKFLOW_NAME)
class SessionWorkflow:
    """One durable workflow that owns one session's queued execution."""

    def __init__(self) -> None:
        self._session_id: str | None = None
        self._activity_task_queue: str | None = None
        self._wake_count = 0
        self._shutdown_requested = False
        self._current_message_id: str | None = None
        self._processed_message_count = 0
        self._external_tool_result: ExternalToolResultSignal | None = None
        self._activities = SessionWorkflowActivityClient()
        self._turn_runner = RuntimeTurnRunner(
            activities=self._activities,
            shutdown_requested=lambda: self._shutdown_requested,
            get_external_tool_result=lambda: self._external_tool_result,
            set_external_tool_result=self._set_external_tool_result,
        )

    @workflow.signal(name=SESSION_WORKFLOW_EXTERNAL_TOOL_RESULT_SIGNAL)
    def external_tool_result(self, signal: ExternalToolResultSignal) -> None:
        """Receive a caller-executed tool result for the current wait boundary."""
        self._external_tool_result = signal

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
        self._activity_task_queue = input.activity_task_queue or "dari-sessions"
        idle_timeout_seconds = (
            input.idle_timeout_seconds or DEFAULT_SESSION_IDLE_TIMEOUT_SECONDS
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
                        continue_as_new_after_messages=(continue_as_new_after_messages),
                        activity_task_queue=self._activity_task_queue,
                    )
                )

    async def _drain_queued_messages(self) -> None:
        if self._session_id is None:
            raise RuntimeError("Session workflow has not been initialized.")

        while not self._shutdown_requested:
            message = await self._activities.claim_next_queued_message(self._session_id)
            if message is None:
                await self._suspend_session_sandbox_if_present()
                return

            self._current_message_id = message.message_id
            result = await self._turn_runner.run(
                session_id=message.session_id,
                message_id=message.message_id,
            )
            await self._complete_processed_message(
                session_id=message.session_id,
                message_id=message.message_id,
                result=result,
            )
            self._processed_message_count += 1
            self._current_message_id = None

    async def _complete_processed_message(
        self,
        *,
        session_id: str,
        message_id: str,
        result: SessionTurnResult,
    ) -> None:
        try:
            await self._activities.complete_processed_message(
                session_id=session_id,
                message_id=message_id,
                result=result,
            )
        except (ActivityError, ApplicationError) as exc:
            if not is_non_retryable_failure(exc):
                raise
            # Session/message state was torn down under us (e.g. the user deleted
            # the session mid-run). Drop the message and let the drain loop continue.
            workflow.logger.warning(
                "complete_processed_message_user_error",
                extra={
                    "session_id": session_id,
                    "message_id": message_id,
                    "error": extract_failure_error(exc),
                },
            )

    async def _suspend_session_sandbox_if_present(self) -> None:
        if self._session_id is None:
            return
        try:
            await self._activities.suspend_session_sandbox_if_present(self._session_id)
        except Exception:
            # Cleanup path - don't mask the original failure that triggered
            # suspension, but surface the sandbox leak in logs + metrics.
            workflow.logger.exception(
                "session_sandbox_suspend_failed",
                extra={"session_id": self._session_id},
            )

    def _set_external_tool_result(
        self,
        value: ExternalToolResultSignal | None,
    ) -> None:
        self._external_tool_result = value
