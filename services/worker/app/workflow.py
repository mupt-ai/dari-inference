"""Minimal Temporal workflow for durable session ownership."""

from __future__ import annotations

from datetime import timedelta

from temporalio import workflow

DEFAULT_IDLE_TIMEOUT_SECONDS = 1800

with workflow.unsafe.imports_passed_through():
    from agent_host.contracts import (
        SESSION_WORKFLOW_NAME,
        SessionWorkflowInput,
        SessionWorkflowState,
        SessionWorkflowWakeSignal,
    )


@workflow.defn(name=SESSION_WORKFLOW_NAME)
class SessionWorkflow:
    """Idle-until-signaled workflow keyed by session ID."""

    def __init__(self) -> None:
        self._session_id: str | None = None
        self._wake_count = 0
        self._shutdown_requested = False

    @workflow.signal
    def wake(self, signal: SessionWorkflowWakeSignal) -> None:
        """Reset the idle timer after external work arrives."""
        del signal
        self._wake_count += 1

    @workflow.signal
    def shutdown(self) -> None:
        """Terminate the workflow immediately."""
        self._shutdown_requested = True

    @workflow.query
    def get_state(self) -> SessionWorkflowState:
        """Expose current workflow state for tests and observability."""
        return SessionWorkflowState(
            session_id=self._session_id,
            wake_count=self._wake_count,
            shutdown_requested=self._shutdown_requested,
        )

    @workflow.run
    async def run(self, input: SessionWorkflowInput) -> str:
        """Wait for wake signals until the session goes idle or is shut down."""
        self._session_id = input.session_id
        idle_timeout = timedelta(
            seconds=input.idle_timeout_seconds or DEFAULT_IDLE_TIMEOUT_SECONDS
        )
        observed_wake_count = self._wake_count

        while True:
            try:
                await workflow.wait_condition(
                    lambda: self._shutdown_requested
                    or self._wake_count != observed_wake_count,
                    timeout=idle_timeout,
                )
            except TimeoutError:
                return "idle_timeout"

            if self._shutdown_requested:
                return "shutdown"

            observed_wake_count = self._wake_count
