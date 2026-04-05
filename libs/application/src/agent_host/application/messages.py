"""Application services for durable message resources."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_host.contracts import MessageResponse
from agent_host.db import Message
from agent_host.domain import MessageStatus

from .errors import MessageNotFoundError, MessageWaitTimeoutError
from .message_queue import (
    MessageProcessingResult,
    MessageQueueService,
    QueuedMessageWorkItem,
)
from .sessions import SessionService


class MessageService:
    """Create, fetch, and synchronously execute durable session messages."""

    def __init__(
        self,
        *,
        queue_service: MessageQueueService | None = None,
        session_service: SessionService | None = None,
    ) -> None:
        self._queue_service = queue_service or MessageQueueService()
        self._session_service = session_service or SessionService()

    async def enqueue_message(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        principal_id: str,
        parts: list[dict[str, Any]],
        metadata: dict[str, Any] | None = None,
    ) -> MessageResponse:
        """Persist a queued message after confirming session access."""
        await self._session_service.require_accessible_session(
            session,
            session_id,
            principal_id=principal_id,
        )
        queued = await self._queue_service.enqueue_message(
            session,
            session_id=session_id,
            parts=parts,
            metadata=metadata,
        )
        return await self.get_message(
            session,
            session_id=session_id,
            message_id=queued.id,
            principal_id=principal_id,
        )

    async def send_message_sync(
        self,
        session: AsyncSession,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        session_id: str,
        principal_id: str,
        parts: list[dict[str, Any]],
        metadata: dict[str, Any] | None = None,
        processor: Callable[
            [QueuedMessageWorkItem], Awaitable[MessageProcessingResult]
        ],
        poll_interval_seconds: float = 0.01,
        timeout_seconds: float = 5.0,
    ) -> MessageResponse:
        """Queue a message, drive execution, and wait for its terminal record."""
        queued = await self.enqueue_message(
            session,
            session_id=session_id,
            principal_id=principal_id,
            parts=parts,
            metadata=metadata,
        )
        await self._queue_service.process_session_queue(
            session_factory,
            session_id=session_id,
            processor=processor,
        )
        return await self.wait_for_terminal_message(
            session_factory,
            session_id=session_id,
            message_id=queued.id,
            principal_id=principal_id,
            poll_interval_seconds=poll_interval_seconds,
            timeout_seconds=timeout_seconds,
        )

    async def process_session_queue(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        session_id: str,
        processor: Callable[
            [QueuedMessageWorkItem], Awaitable[MessageProcessingResult]
        ],
    ) -> bool:
        """Drive queued work for one session using the shared queue coordinator."""
        return await self._queue_service.process_session_queue(
            session_factory,
            session_id=session_id,
            processor=processor,
        )

    async def get_message(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        message_id: str,
        principal_id: str,
    ) -> MessageResponse:
        """Return one accessible message for a session."""
        await self._session_service.require_accessible_session(
            session,
            session_id,
            principal_id=principal_id,
        )
        result = await session.execute(
            select(Message).where(
                Message.id == message_id,
                Message.session_id == session_id,
            )
        )
        record = result.scalar_one_or_none()
        if record is None:
            raise MessageNotFoundError(
                f"Unknown message {message_id!r} for session {session_id!r}."
            )
        return self._build_response(record)

    async def wait_for_terminal_message(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        session_id: str,
        message_id: str,
        principal_id: str,
        poll_interval_seconds: float = 0.01,
        timeout_seconds: float = 5.0,
    ) -> MessageResponse:
        """Poll the durable message record until it reaches a terminal state."""
        deadline = asyncio.get_running_loop().time() + timeout_seconds
        while True:
            async with session_factory() as session:
                response = await self.get_message(
                    session,
                    session_id=session_id,
                    message_id=message_id,
                    principal_id=principal_id,
                )
            if response.status in {MessageStatus.COMPLETED, MessageStatus.FAILED}:
                return response
            if asyncio.get_running_loop().time() >= deadline:
                raise MessageWaitTimeoutError(
                    f"Timed out waiting for message {message_id!r}."
                )
            await asyncio.sleep(poll_interval_seconds)

    @staticmethod
    def _build_response(record: Message) -> MessageResponse:
        created_at = _normalize_datetime(record.created_at)
        completed_at = _normalize_datetime(record.completed_at)
        return MessageResponse(
            id=record.id,
            session_id=record.session_id,
            status=MessageStatus(record.status),
            output=record.output,
            attempt=record.attempt,
            created_at=created_at,
            completed_at=completed_at,
        )


def _normalize_datetime(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value
