"""Application service for durable session workflow execution steps."""

from __future__ import annotations

from copy import deepcopy

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_host.contracts import (
    ClaimedQueuedMessage,
    MessageResponse,
    PreparedSessionExecution,
    SessionTurnResult,
)
from agent_host.db import Message, Session, Version

from .messages import MessageProcessingResult, MessageService
from .messages import MessageEventSpec


class SessionExecutionService:
    """Own durable session execution state transitions for the worker."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        message_service: MessageService,
    ) -> None:
        self._session_factory = session_factory
        self._message_service = message_service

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
            message = await session.get(Message, message_id)
            if message is None or message.session_id != session_id:
                raise RuntimeError(
                    f"Unknown message {message_id!r} for session {session_id!r}."
                )

            return PreparedSessionExecution(
                session_id=session_id,
                message_id=message_id,
                attempt=message.attempt,
                version_id=version.id,
                manifest_json=deepcopy(version.manifest_json),
                message_parts=deepcopy(message.parts),
                message_metadata=deepcopy(message.message_metadata),
                runtime_metadata_json=deepcopy(version.runtime_metadata_json),
                execution_backend_id=version.execution_backend_id,
            )

    async def complete_processed_message(
        self,
        session_id: str,
        message_id: str,
        result: SessionTurnResult,
    ) -> MessageResponse:
        """Persist the terminal state for one claimed message."""
        processing_result = MessageProcessingResult(
            status=result.status,
            output=deepcopy(result.output),
            events=tuple(
                MessageEventSpec(
                    event_type=event.event_type,
                    data=deepcopy(event.data),
                )
                for event in result.events
            ),
        )
        async with self._session_factory() as session:
            return await self._message_service.complete_processed_message(
                session,
                session_id=session_id,
                message_id=message_id,
                result=processing_result,
            )
