"""Application services for durable session messages."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import MessageResponse
from agent_host.db import Agent, Message, Session
from agent_host.domain import MessageStatus, generate_prefixed_id

from .errors import SessionAccessError, SessionNotFoundError


class MessageService:
    """Append durable messages to a session in FIFO order."""

    async def enqueue_message(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        principal_id: str,
        parts: list[dict[str, Any]],
        metadata: dict[str, Any] | None = None,
    ) -> MessageResponse:
        """Persist an async message and update the session summary."""
        now = datetime.now(tz=UTC)
        session_record = await self._require_accessible_session(
            session,
            session_id,
            principal_id=principal_id,
            lock_for_update=True,
        )

        current_max = await session.scalar(
            select(func.max(Message.sequence_number)).where(
                Message.session_id == session_id
            )
        )
        sequence_number = 1 if current_max is None else int(current_max) + 1

        message = Message(
            id=generate_prefixed_id("msg"),
            session_id=session_id,
            sequence_number=sequence_number,
            parts=list(parts),
            message_metadata=dict(metadata) if metadata is not None else None,
            status=MessageStatus.QUEUED.value,
            attempt=1,
            output=None,
            created_at=now,
            completed_at=None,
        )
        session.add(message)
        await session.flush()
        session_record.last_message_id = message.id
        session_record.last_message_status = MessageStatus.QUEUED.value
        await session.commit()
        return self._build_response(message)

    async def _require_accessible_session(
        self,
        session: AsyncSession,
        session_id: str,
        *,
        principal_id: str,
        lock_for_update: bool,
    ) -> Session:
        query = select(Session).where(Session.id == session_id)
        if lock_for_update:
            query = query.with_for_update()

        result = await session.execute(query)
        record = result.scalar_one_or_none()
        if record is None:
            raise SessionNotFoundError(f"Unknown session {session_id!r}.")

        agent = await session.get(Agent, record.agent_id)
        if agent is None:
            raise SessionNotFoundError(f"Unknown session {session_id!r}.")
        if agent.owner_principal_id != principal_id:
            raise SessionAccessError(
                f"Principal {principal_id!r} cannot access session {session_id!r}."
            )
        return record

    @staticmethod
    def _build_response(message: Message) -> MessageResponse:
        created_at = _normalize_utc(message.created_at)
        completed_at = _normalize_utc(message.completed_at)
        assert created_at is not None
        return MessageResponse(
            id=message.id,
            session_id=message.session_id,
            sequence_number=message.sequence_number,
            parts=list(message.parts),
            metadata=message.message_metadata,
            status=MessageStatus(message.status),
            attempt=message.attempt,
            output=message.output,
            created_at=created_at,
            completed_at=completed_at,
        )


def _normalize_utc(value: datetime | None) -> datetime | None:
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=UTC)
