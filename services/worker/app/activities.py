"""Temporal activities for the session workflow v2 skeleton."""

from __future__ import annotations

from copy import deepcopy
from typing import Literal, cast

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from temporalio import activity

from agent_host.application import MessageProcessingResult, MessageService
from agent_host.contracts import (
    CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
    ClaimedQueuedMessage,
    COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME,
    PREPARE_SESSION_EXECUTION_ACTIVITY_NAME,
    RUN_TURN_STUB_ACTIVITY_NAME,
    MessageResponse,
    PreparedSessionExecution,
    SessionTurnResult,
)
from agent_host.db import Session, Version

TURN_RUNNER_NOT_IMPLEMENTED_MESSAGE = (
    "Managed session turn runner is not implemented yet."
)
ProcessorStatus = Literal["completed", "failed"]


class SessionWorkflowActivities:
    """DB-backed activity implementations for one session workflow."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        message_service: MessageService,
    ) -> None:
        self._session_factory = session_factory
        self._message_service = message_service

    @activity.defn(name=CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME)
    async def claim_next_queued_message(
        self,
        session_id: str,
    ) -> ClaimedQueuedMessage | None:
        """Claim the next queued message in order for one session."""
        async with self._session_factory() as session:
            message = await self._message_service.start_next_queued_message(
                session,
                session_id=session_id,
            )
        if message is None:
            return None
        return ClaimedQueuedMessage(
            session_id=message.session_id,
            message_id=message.id,
        )

    @activity.defn(name=PREPARE_SESSION_EXECUTION_ACTIVITY_NAME)
    async def prepare_session_execution(
        self,
        session_id: str,
        message_id: str,
    ) -> PreparedSessionExecution:
        """Load the pinned session/version refs for one claimed message."""
        async with self._session_factory() as session:
            session_record = await session.get(Session, session_id)
            if session_record is None:
                raise RuntimeError(f"Unknown session {session_id!r}.")

            version = await session.get(Version, session_record.version_id)
            if version is None:
                raise RuntimeError(
                    f"Session {session_id!r} is pinned to a missing version."
                )

            return PreparedSessionExecution(
                session_id=session_id,
                message_id=message_id,
                version_id=version.id,
                manifest_json=deepcopy(version.manifest_json),
                runtime_metadata_json=deepcopy(version.runtime_metadata_json),
            )

    @activity.defn(name=RUN_TURN_STUB_ACTIVITY_NAME)
    async def run_turn_stub(
        self,
        prepared: dict,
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
        result: dict,
    ) -> MessageResponse:
        """Persist the terminal state for one claimed message."""
        processing_result = self._build_processing_result(result)
        async with self._session_factory() as session:
            return await self._message_service.complete_processed_message(
                session,
                session_id=session_id,
                message_id=message_id,
                result=processing_result,
            )

    @staticmethod
    def _build_processing_result(
        result: SessionTurnResult | dict,
    ) -> MessageProcessingResult:
        if isinstance(result, SessionTurnResult):
            status = result.status
            output = cast(dict[str, object] | None, deepcopy(result.output))
        else:
            status = cast(ProcessorStatus, result["status"])
            output = cast(dict[str, object] | None, deepcopy(result.get("output")))
        return MessageProcessingResult(
            status=status,
            output=output,
        )
