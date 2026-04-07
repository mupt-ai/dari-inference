"""Application services for durable session messages."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import MessageEventRecord, MessageResponse
from agent_host.db import Agent, Message, MessageEvent, Session
from agent_host.domain import MessageStatus, generate_prefixed_id

from .errors import (
    MessageNotFoundError,
    MessageWaitTimeoutError,
    SessionAccessError,
    SessionNotFoundError,
)

ProcessorStatus = Literal["completed", "failed"]


@dataclass(frozen=True, slots=True)
class MessageEventSpec:
    """One event emitted during durable message processing."""

    event_type: str
    data: dict[str, Any]


@dataclass(frozen=True, slots=True)
class MessageProcessingResult:
    """Terminal processing state for one durable message."""

    status: ProcessorStatus
    output: dict[str, object] | None = None
    events: tuple[MessageEventSpec, ...] = ()


@dataclass(frozen=True, slots=True)
class MessageEventSnapshot:
    """One polled snapshot of a message's persisted event stream."""

    status: MessageStatus
    events: tuple[MessageEventRecord, ...]


class MessageService:
    """Append durable messages to a session and optionally execute them inline."""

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
        await self._append_message_event(
            session,
            message_id=message.id,
            session_id=session_id,
            event_type="message.status",
            data={
                "id": message.id,
                "status": MessageStatus.QUEUED.value,
                "attempt": message.attempt,
            },
            created_at=now,
        )
        session_record.last_message_id = message.id
        session_record.last_message_status = MessageStatus.QUEUED.value
        await session.commit()
        return self._build_response(message)

    async def send_message_sync(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        principal_id: str,
        parts: list[dict[str, Any]],
        metadata: dict[str, Any] | None = None,
        processor: Callable[[MessageResponse], Awaitable[MessageProcessingResult]],
        timeout_seconds: float = 5.0,
    ) -> MessageResponse:
        """Persist a message, execute it inline, and store the terminal result."""
        queued = await self.enqueue_message(
            session,
            session_id=session_id,
            principal_id=principal_id,
            parts=parts,
            metadata=metadata,
        )
        await self._set_message_status(
            session,
            session_id=session_id,
            message_id=queued.id,
            principal_id=principal_id,
            status=MessageStatus.RUNNING.value,
        )

        try:
            result = await asyncio.wait_for(
                processor(queued),
                timeout=timeout_seconds,
            )
        except TimeoutError as exc:
            timeout_message = f"Timed out waiting for message {queued.id!r}."
            await self._complete_message(
                session,
                session_id=session_id,
                message_id=queued.id,
                principal_id=principal_id,
                status=MessageStatus.FAILED.value,
                output={"error": {"message": timeout_message}},
                events=(),
            )
            raise MessageWaitTimeoutError(timeout_message) from exc
        except Exception as exc:  # pragma: no cover - defensive fallback
            result = MessageProcessingResult(
                status="failed",
                output={"error": {"message": str(exc)}},
            )

        terminal_status = (
            MessageStatus.COMPLETED.value
            if result.status == "completed"
            else MessageStatus.FAILED.value
        )
        return await self._complete_message(
            session,
            session_id=session_id,
            message_id=queued.id,
            principal_id=principal_id,
            status=terminal_status,
            output=result.output,
            events=result.events,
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
        record = await self._get_message_record(
            session,
            session_id=session_id,
            message_id=message_id,
            principal_id=principal_id,
        )
        return self._build_response(record)

    async def list_message_events(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        message_id: str,
        principal_id: str,
        after_sequence: int = 0,
    ) -> list[MessageEventRecord]:
        """Return persisted events for one accessible durable message."""
        record = await self._get_message_record(
            session,
            session_id=session_id,
            message_id=message_id,
            principal_id=principal_id,
        )
        result = await session.execute(
            select(MessageEvent)
            .where(
                MessageEvent.message_id == record.id,
                MessageEvent.session_id == session_id,
                MessageEvent.sequence_number > after_sequence,
            )
            .order_by(MessageEvent.sequence_number.asc())
        )
        return [self._build_event_record(event) for event in result.scalars()]

    async def get_message_event_snapshot(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        message_id: str,
        principal_id: str,
        after_sequence: int = 0,
    ) -> MessageEventSnapshot:
        """Return one message status snapshot plus events after a sequence cursor."""
        record = await self._get_message_record(
            session,
            session_id=session_id,
            message_id=message_id,
            principal_id=principal_id,
        )
        result = await session.execute(
            select(MessageEvent)
            .where(
                MessageEvent.message_id == record.id,
                MessageEvent.session_id == session_id,
                MessageEvent.sequence_number > after_sequence,
            )
            .order_by(MessageEvent.sequence_number.asc())
        )
        return MessageEventSnapshot(
            status=MessageStatus(record.status),
            events=tuple(self._build_event_record(event) for event in result.scalars()),
        )

    async def _set_message_status(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        message_id: str,
        principal_id: str,
        status: str,
    ) -> None:
        session_record = await self._require_accessible_session(
            session,
            session_id,
            principal_id=principal_id,
            lock_for_update=True,
        )
        result = await session.execute(
            select(Message)
            .where(
                Message.id == message_id,
                Message.session_id == session_id,
            )
            .with_for_update()
        )
        message = result.scalar_one_or_none()
        if message is None:
            raise MessageNotFoundError(
                f"Unknown message {message_id!r} for session {session_id!r}."
            )

        message.status = status
        if session_record.last_message_id == message.id:
            session_record.last_message_status = status
        await self._append_message_event(
            session,
            message_id=message.id,
            session_id=session_id,
            event_type="message.status",
            data={
                "id": message.id,
                "status": status,
                "attempt": message.attempt,
            },
            created_at=datetime.now(tz=UTC),
        )
        await session.commit()

    async def _complete_message(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        message_id: str,
        principal_id: str,
        status: str,
        output: dict[str, object] | None,
        events: tuple[MessageEventSpec, ...],
    ) -> MessageResponse:
        session_record = await self._require_accessible_session(
            session,
            session_id,
            principal_id=principal_id,
            lock_for_update=True,
        )
        result = await session.execute(
            select(Message)
            .where(
                Message.id == message_id,
                Message.session_id == session_id,
            )
            .with_for_update()
        )
        message = result.scalar_one_or_none()
        if message is None:
            raise MessageNotFoundError(
                f"Unknown message {message_id!r} for session {session_id!r}."
            )

        completed_at = datetime.now(tz=UTC)
        message.status = status
        message.output = output
        message.completed_at = completed_at
        for event in events:
            await self._append_message_event(
                session,
                message_id=message.id,
                session_id=session_id,
                event_type=event.event_type,
                data=event.data,
                created_at=completed_at,
            )
        await self._append_message_event(
            session,
            message_id=message.id,
            session_id=session_id,
            event_type=(
                "message.completed"
                if status == MessageStatus.COMPLETED.value
                else "message.failed"
            ),
            data={
                "id": message.id,
                "status": status,
                "completed_at": completed_at.isoformat().replace("+00:00", "Z"),
            },
            created_at=completed_at,
        )
        if session_record.last_message_id == message.id:
            session_record.last_message_status = status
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
        if record.organization_id != principal_id:
            raise SessionAccessError(
                f"Organization {principal_id!r} cannot access session {session_id!r}."
            )
        return record

    async def _get_message_record(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        message_id: str,
        principal_id: str,
    ) -> Message:
        await self._require_accessible_session(
            session,
            session_id,
            principal_id=principal_id,
            lock_for_update=False,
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

    @staticmethod
    def _build_event_record(record: MessageEvent) -> MessageEventRecord:
        created_at = _normalize_utc(record.created_at)
        assert created_at is not None
        return MessageEventRecord(
            event_id=f"evt_{record.sequence_number}",
            message_id=record.message_id,
            session_id=record.session_id,
            sequence_number=record.sequence_number,
            event_type=record.event_type,
            data=dict(record.data),
            created_at=created_at,
        )

    @staticmethod
    async def _next_message_event_sequence(
        session: AsyncSession,
        *,
        message_id: str,
    ) -> int:
        result = await session.execute(
            select(func.max(MessageEvent.sequence_number)).where(
                MessageEvent.message_id == message_id
            )
        )
        current_max = result.scalar_one()
        if current_max is None:
            return 1
        return int(current_max) + 1

    async def _append_message_event(
        self,
        session: AsyncSession,
        *,
        message_id: str,
        session_id: str,
        event_type: str,
        data: dict[str, Any],
        created_at: datetime,
    ) -> MessageEvent:
        event = MessageEvent(
            message_id=message_id,
            sequence_number=await self._next_message_event_sequence(
                session,
                message_id=message_id,
            ),
            session_id=session_id,
            event_type=event_type,
            data=data,
            created_at=created_at,
        )
        session.add(event)
        await session.flush()
        return event


def _normalize_utc(value: datetime | None) -> datetime | None:
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=UTC)
