"""Temporal activities for the session workflow v2 skeleton."""

from __future__ import annotations

from temporalio import activity

from agent_host.application import SessionExecutionService
from agent_host.contracts import (
    ClaimedQueuedMessage,
    MessageResponse,
    PreparedSessionExecution,
    SessionTurnResult,
)
from app.activity_names import (
    CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
    COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME,
    PREPARE_SESSION_EXECUTION_ACTIVITY_NAME,
    RUN_TURN_STUB_ACTIVITY_NAME,
)

TURN_RUNNER_NOT_IMPLEMENTED_MESSAGE = (
    "Managed session turn runner is not implemented yet."
)


class SessionWorkflowActivities:
    """DB-backed activity implementations for one session workflow."""

    def __init__(
        self,
        *,
        execution_service: SessionExecutionService,
    ) -> None:
        self._execution_service = execution_service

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

    @activity.defn(name=RUN_TURN_STUB_ACTIVITY_NAME)
    async def run_turn_stub(
        self,
        prepared: PreparedSessionExecution,
    ) -> SessionTurnResult:
        """Return the fixed placeholder result for the v2 skeleton."""
        del prepared
        return SessionTurnResult(
            status="failed",
            output={
                "error": {
                    "message": TURN_RUNNER_NOT_IMPLEMENTED_MESSAGE,
                }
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
        return await self._execution_service.complete_processed_message(
            session_id=session_id,
            message_id=message_id,
            result=result,
        )
