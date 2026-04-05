"""Lease-backed ordered message queue coordination."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_host.db import Message, Session, SessionExecution
from agent_host.domain import MessageStatus, generate_prefixed_id

from .errors import SessionNotFoundError

ProcessorStatus = Literal["completed", "failed"]
DEFAULT_LEASE_DURATION = timedelta(minutes=30)


@dataclass(frozen=True, slots=True)
class QueuedMessageWorkItem:
    """A claimed queued message ready for processing."""

    id: str
    session_id: str
    sequence_number: int
    parts: list[dict[str, Any]]
    metadata: dict[str, Any] | None
    attempt: int
    created_at: datetime


@dataclass(frozen=True, slots=True)
class MessageProcessingResult:
    """Terminal processing state for a queued message."""

    status: ProcessorStatus
    output: dict[str, Any] | None = None


class MessageQueueService:
    """Coordinate durable session execution leases and FIFO message work."""

    async def enqueue_message(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        parts: list[dict[str, Any]],
        metadata: dict[str, Any] | None = None,
    ) -> QueuedMessageWorkItem:
        """Append a durable queued message to a session."""
        now = _utc_now()
        await self._lock_session_execution(session, session_id, now=now)

        sequence_result = await session.execute(
            select(func.max(Message.sequence_number)).where(
                Message.session_id == session_id
            )
        )
        current_max = sequence_result.scalar_one()
        sequence_number = 1 if current_max is None else int(current_max) + 1

        message = Message(
            id=generate_prefixed_id("msg"),
            session_id=session_id,
            sequence_number=sequence_number,
            parts=parts,
            message_metadata=metadata,
            status=MessageStatus.QUEUED.value,
            attempt=1,
            created_at=now,
        )
        session.add(message)
        await session.flush()
        await self._set_session_last_message(
            session,
            session_id=session_id,
            message_id=message.id,
            status=MessageStatus.QUEUED.value,
        )
        await session.commit()

        return self._build_work_item(message)

    async def try_acquire_session_lease(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        lease_duration: timedelta = DEFAULT_LEASE_DURATION,
    ) -> str | None:
        """Try to acquire exclusive processing for a session."""
        now = _utc_now()
        execution = await self._lock_session_execution(session, session_id, now=now)
        lease_expires_at = _normalize_utc(execution.lease_expires_at)

        if (
            execution.state == "active"
            and lease_expires_at is not None
            and lease_expires_at > now
        ):
            await session.rollback()
            return None

        execution.state = "active"
        execution.lease_token = generate_prefixed_id("lease")
        execution.lease_expires_at = now + lease_duration
        execution.updated_at = now
        await session.commit()
        return execution.lease_token

    async def release_session_lease(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        lease_token: str,
    ) -> None:
        """Release an active session execution lease."""
        execution = await self._lock_session_execution(
            session,
            session_id,
            now=_utc_now(),
        )
        if execution.lease_token != lease_token:
            await session.rollback()
            return

        execution.state = "idle"
        execution.lease_token = None
        execution.lease_expires_at = None
        execution.updated_at = _utc_now()
        await session.commit()

    async def process_session_queue(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        session_id: str,
        processor: Callable[
            [QueuedMessageWorkItem], Awaitable[MessageProcessingResult]
        ],
        lease_duration: timedelta = DEFAULT_LEASE_DURATION,
    ) -> bool:
        """Process queued messages for a session in sequence under one lease."""
        async with session_factory() as acquisition_session:
            lease_token = await self.try_acquire_session_lease(
                acquisition_session,
                session_id=session_id,
                lease_duration=lease_duration,
            )

        if lease_token is None:
            return False

        try:
            while True:
                async with session_factory() as claim_session:
                    claimed = await self._claim_next_queued_message(
                        claim_session,
                        session_id=session_id,
                        lease_token=lease_token,
                        lease_duration=lease_duration,
                    )
                    await claim_session.commit()

                if claimed is None:
                    async with session_factory() as release_session:
                        released = await self._release_if_idle(
                            release_session,
                            session_id=session_id,
                            lease_token=lease_token,
                            lease_duration=lease_duration,
                        )
                        await release_session.commit()
                    if released:
                        return True
                    continue

                try:
                    result = await processor(claimed)
                except Exception as exc:  # pragma: no cover - defensive fallback
                    result = MessageProcessingResult(
                        status="failed",
                        output={"error": {"message": str(exc)}},
                    )

                async with session_factory() as completion_session:
                    await self._complete_message(
                        completion_session,
                        session_id=session_id,
                        message_id=claimed.id,
                        lease_token=lease_token,
                        status=result.status,
                        output=result.output,
                        lease_duration=lease_duration,
                    )
                    await completion_session.commit()
        finally:
            async with session_factory() as cleanup_session:
                await self.release_session_lease(
                    cleanup_session,
                    session_id=session_id,
                    lease_token=lease_token,
                )

    async def _claim_next_queued_message(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        lease_token: str,
        lease_duration: timedelta,
    ) -> QueuedMessageWorkItem | None:
        now = _utc_now()
        execution = await self._lock_session_execution(session, session_id, now=now)
        if execution.lease_token != lease_token:
            return None

        result = await session.execute(
            select(Message)
            .where(
                Message.session_id == session_id,
                Message.status == MessageStatus.QUEUED.value,
            )
            .order_by(Message.sequence_number.asc())
            .limit(1)
            .with_for_update()
        )
        message = result.scalar_one_or_none()
        execution.lease_expires_at = now + lease_duration
        execution.updated_at = now

        if message is None:
            return None

        message.status = MessageStatus.RUNNING.value
        await self._set_session_last_message_status_if_current(
            session,
            session_id=session_id,
            message_id=message.id,
            status=MessageStatus.RUNNING.value,
        )
        await session.flush()
        return self._build_work_item(message)

    async def _complete_message(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        message_id: str,
        lease_token: str,
        status: ProcessorStatus,
        output: dict[str, Any] | None,
        lease_duration: timedelta,
    ) -> None:
        now = _utc_now()
        execution = await self._lock_session_execution(session, session_id, now=now)
        if execution.lease_token != lease_token:
            msg = f"Session {session_id!r} is not actively leased."
            raise RuntimeError(msg)

        result = await session.execute(
            select(Message).where(Message.id == message_id).with_for_update()
        )
        message = result.scalar_one()
        message.status = status
        message.output = output
        message.completed_at = now
        execution.lease_expires_at = now + lease_duration
        execution.updated_at = now
        await self._set_session_last_message_status_if_current(
            session,
            session_id=session_id,
            message_id=message_id,
            status=status,
        )
        await session.flush()

    async def _release_if_idle(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        lease_token: str,
        lease_duration: timedelta,
    ) -> bool:
        now = _utc_now()
        execution = await self._lock_session_execution(session, session_id, now=now)
        if execution.lease_token != lease_token:
            return True

        has_queued = await session.scalar(
            select(Message.id)
            .where(
                Message.session_id == session_id,
                Message.status == MessageStatus.QUEUED.value,
            )
            .limit(1)
        )
        if has_queued is not None:
            execution.lease_expires_at = now + lease_duration
            execution.updated_at = now
            await session.flush()
            return False

        execution.state = "idle"
        execution.lease_token = None
        execution.lease_expires_at = None
        execution.updated_at = now
        await session.flush()
        return True

    async def _lock_session_execution(
        self,
        session: AsyncSession,
        session_id: str,
        *,
        now: datetime,
    ) -> SessionExecution:
        result = await session.execute(
            select(SessionExecution)
            .where(SessionExecution.session_id == session_id)
            .with_for_update()
        )
        execution = result.scalar_one_or_none()
        if execution is not None:
            return execution

        session_record = await session.get(Session, session_id)
        if session_record is None:
            raise SessionNotFoundError(f"Unknown session {session_id!r}.")

        execution = SessionExecution(
            session_id=session_id,
            state="idle",
            created_at=now,
            updated_at=now,
        )
        session.add(execution)
        try:
            await session.flush()
        except IntegrityError:
            await session.rollback()
            result = await session.execute(
                select(SessionExecution)
                .where(SessionExecution.session_id == session_id)
                .with_for_update()
            )
            existing = result.scalar_one_or_none()
            if existing is None:
                raise
            return existing
        return execution

    @staticmethod
    async def _set_session_last_message(
        session: AsyncSession,
        *,
        session_id: str,
        message_id: str,
        status: str,
    ) -> None:
        await session.execute(
            update(Session)
            .where(Session.id == session_id)
            .values(
                last_message_id=message_id,
                last_message_status=status,
            )
        )

    @staticmethod
    async def _set_session_last_message_status_if_current(
        session: AsyncSession,
        *,
        session_id: str,
        message_id: str,
        status: str,
    ) -> None:
        await session.execute(
            update(Session)
            .where(
                Session.id == session_id,
                Session.last_message_id == message_id,
            )
            .values(last_message_status=status)
        )

    @staticmethod
    def _build_work_item(message: Message) -> QueuedMessageWorkItem:
        created_at = _normalize_utc(message.created_at)
        assert created_at is not None
        return QueuedMessageWorkItem(
            id=message.id,
            session_id=message.session_id,
            sequence_number=message.sequence_number,
            parts=list(message.parts),
            metadata=message.message_metadata,
            attempt=message.attempt,
            created_at=created_at,
        )


def _normalize_utc(value: datetime | None) -> datetime | None:
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=UTC)


def _utc_now() -> datetime:
    return datetime.now(tz=UTC)
