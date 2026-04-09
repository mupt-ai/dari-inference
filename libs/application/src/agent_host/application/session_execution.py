"""Application service for durable session workflow execution steps."""

from __future__ import annotations

from copy import deepcopy
from typing import Literal, cast

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_host.contracts import (
    ClaimedQueuedMessage,
    MessageResponse,
    PreparedSessionExecution,
    SessionTurnResult,
)
from agent_host.db import Session, Version

from .messages import MessageProcessingResult, MessageService

ProcessorStatus = Literal["completed", "failed"]


class SessionExecutionService:
    """Own durable session execution state transitions for the worker."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        message_service: MessageService | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._message_service = message_service or MessageService()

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

    async def complete_processed_message(
        self,
        session_id: str,
        message_id: str,
        result: SessionTurnResult | dict,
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
