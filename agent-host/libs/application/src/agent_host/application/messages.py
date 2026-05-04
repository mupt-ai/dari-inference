"""Application services for durable session messages and session events."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import (
    MessageEventRecord,
    MessageResponse,
    SessionEventRecord,
    ToolResultEventRequest,
    UserMessageEventRequest,
)
from agent_host.db import (
    Agent,
    Message,
    Session,
    SessionEvent,
    get_message,
    get_message_by_id,
    get_next_message_sequence_number,
    get_next_session_event_sequence_number,
    lookup_file_for_principal,
    lookup_session_for_principal,
)
from agent_host.contracts.json_schema_validation import validate_json_schema_value
from agent_host.domain import MessageStatus, SessionStatus, generate_prefixed_id

from ._utils import _normalize_utc
from .cost_events import CostEventService
from .errors import (
    AgentDeletedError,
    FileAccessError,
    FileNotFoundError,
    MessageNotFoundError,
    SessionAccessError,
    ToolResultConflictError,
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


@dataclass(frozen=True, slots=True)
class SessionEventSnapshot:
    """One polled snapshot of a session event stream."""

    status: SessionStatus
    events: tuple[SessionEventRecord, ...]


class MessageService:
    """Manage session event ingestion and durable message read models."""

    def __init__(self, cost_event_service: CostEventService) -> None:
        self._cost_event_service = cost_event_service

    async def send_session_events(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        principal_id: str,
        events: list[UserMessageEventRequest],
    ) -> list[SessionEventRecord]:
        """Append user-facing events to a session and derive message records."""
        session_record = await self._require_accessible_session(
            session,
            session_id,
            principal_id=principal_id,
            lock_for_update=True,
        )
        await self._require_active_agent(session, session_record)
        await self._cost_event_service.ensure_organization_has_remaining_credit(
            session,
            organization_id=session_record.organization_id,
        )

        persisted_events: list[SessionEventRecord] = []
        for event in events:
            await self._validate_message_parts(
                session,
                parts=event.content,
                principal_id=principal_id,
            )
            message = await self._create_message_record(
                session,
                session_id=session_id,
                parts=event.content,
                metadata=event.metadata,
            )
            user_event = await self._append_session_event(
                session,
                session_id=session_id,
                message_id=message.id,
                event_type="user.message",
                data={
                    "content": list(message.parts),
                    "metadata": message.message_metadata,
                    "message_id": message.id,
                },
            )
            persisted_events.append(self._build_session_event_record(user_event))

            if session_record.status != SessionStatus.RUNNING.value:
                await self._set_session_status(
                    session,
                    session_record=session_record,
                    status=SessionStatus.RUNNING,
                )

            await self._append_session_event(
                session,
                session_id=session_id,
                message_id=message.id,
                event_type="message.status",
                data={
                    "id": message.id,
                    "status": MessageStatus.QUEUED.value,
                    "attempt": message.attempt,
                },
                created_at=message.created_at,
            )
            session_record.last_message_id = message.id
            session_record.last_message_status = MessageStatus.QUEUED.value

        await session.commit()
        return persisted_events

    async def submit_tool_result_event(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        principal_id: str,
        event: ToolResultEventRequest,
    ) -> tuple[list[SessionEventRecord], bool]:
        """Append one validated external tool result event.

        Returns persisted events and whether the caller should signal Temporal.
        Identical duplicate submissions are accepted without appending; duplicates
        for a still-waiting message should signal again.
        """
        session_record = await self._require_accessible_session(
            session,
            session_id,
            principal_id=principal_id,
            lock_for_update=True,
        )
        if session_record.status != SessionStatus.RUNNING.value:
            raise ToolResultConflictError("Session is not running.")
        message = await get_message(
            session,
            session_id=session_id,
            message_id=event.message_id,
            lock_for_update=True,
        )
        if message is None:
            raise MessageNotFoundError(
                f"Unknown message {event.message_id!r} for session {session_id!r}."
            )
        new_data = {
            "message_id": event.message_id,
            "tool_call_id": event.tool_call_id,
            "result": event.result,
            "is_error": event.is_error,
        }
        if message.status != MessageStatus.WAITING_FOR_TOOL.value:
            existing_result = await self._find_latest_tool_result_event(
                session,
                session_id=session_id,
                message_id=event.message_id,
                tool_call_id=event.tool_call_id,
            )
            if existing_result is not None:
                if existing_result.data == new_data:
                    return [self._build_session_event_record(existing_result)], False
                raise ToolResultConflictError(
                    "A different result was already submitted for this tool call."
                )
            raise ToolResultConflictError("Message is not waiting for a tool result.")

        request_event = await self._find_current_tool_call_requested_event(
            session,
            session_id=session_id,
            message_id=event.message_id,
            tool_call_id=event.tool_call_id,
        )
        if request_event is None:
            existing_result = await self._find_latest_tool_result_event(
                session,
                session_id=session_id,
                message_id=event.message_id,
                tool_call_id=event.tool_call_id,
            )
            if existing_result is not None:
                if existing_result.data == new_data:
                    return [self._build_session_event_record(existing_result)], False
                raise ToolResultConflictError(
                    "A different result was already submitted for this tool call."
                )
            raise ToolResultConflictError("No matching pending tool call was found.")

        existing_result = await self._find_latest_tool_result_event(
            session,
            session_id=session_id,
            message_id=event.message_id,
            tool_call_id=event.tool_call_id,
            after_sequence=request_event.sequence_number,
        )
        if existing_result is not None:
            if existing_result.data == new_data:
                return [self._build_session_event_record(existing_result)], True
            raise ToolResultConflictError(
                "A different result was already submitted for this tool call."
            )

        if not event.is_error:
            output_schema = request_event.data.get("output_schema")
            validation_error = validate_json_schema_value(
                output_schema, event.result, path="result"
            )
            if validation_error is not None:
                raise ValueError(
                    f"tool.result failed output schema validation: {validation_error}"
                )

        persisted = await self._append_session_event(
            session,
            session_id=session_id,
            message_id=event.message_id,
            event_type="tool.result",
            data=new_data,
        )
        await session.commit()
        return [self._build_session_event_record(persisted)], True

    async def list_messages(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        principal_id: str,
    ) -> list[MessageResponse]:
        """Return all accessible messages for a session."""
        await self._require_accessible_session(
            session,
            session_id,
            principal_id=principal_id,
            lock_for_update=False,
        )
        result = await session.execute(
            select(Message)
            .where(Message.session_id == session_id)
            .order_by(Message.sequence_number.asc())
        )
        return [self._build_response(message) for message in result.scalars()]

    async def get_message(
        self,
        session: AsyncSession,
        *,
        message_id: str,
        principal_id: str,
    ) -> MessageResponse:
        """Return one accessible message by ID."""
        record = await self._get_message_record(
            session,
            message_id=message_id,
            principal_id=principal_id,
        )
        return self._build_response(record)

    async def list_session_events(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        principal_id: str,
        after_sequence: int = 0,
    ) -> list[SessionEventRecord]:
        """Return persisted events for one accessible session."""
        await self._require_accessible_session(
            session,
            session_id,
            principal_id=principal_id,
            lock_for_update=False,
        )
        result = await session.execute(
            select(SessionEvent)
            .where(
                SessionEvent.session_id == session_id,
                SessionEvent.sequence_number > after_sequence,
            )
            .order_by(SessionEvent.sequence_number.asc())
        )
        return [self._build_session_event_record(event) for event in result.scalars()]

    async def get_session_event_snapshot(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        principal_id: str,
        after_sequence: int = 0,
    ) -> SessionEventSnapshot:
        """Return a session status snapshot plus events after a sequence cursor."""
        session_record = await self._require_accessible_session(
            session,
            session_id,
            principal_id=principal_id,
            lock_for_update=False,
        )
        result = await session.execute(
            select(SessionEvent)
            .where(
                SessionEvent.session_id == session_id,
                SessionEvent.sequence_number > after_sequence,
            )
            .order_by(SessionEvent.sequence_number.asc())
        )
        return SessionEventSnapshot(
            status=SessionStatus(session_record.status),
            events=tuple(
                self._build_session_event_record(event) for event in result.scalars()
            ),
        )

    async def get_message_event_snapshot(
        self,
        session: AsyncSession,
        *,
        message_id: str,
        principal_id: str,
        after_sequence: int = 0,
    ) -> MessageEventSnapshot:
        """Return one message status snapshot plus events after a sequence cursor."""
        record = await self._get_message_record(
            session,
            message_id=message_id,
            principal_id=principal_id,
        )
        result = await session.execute(
            select(SessionEvent)
            .where(
                SessionEvent.session_id == record.session_id,
                SessionEvent.message_id == record.id,
                SessionEvent.event_type != "user.message",
                SessionEvent.sequence_number > after_sequence,
            )
            .order_by(SessionEvent.sequence_number.asc())
        )
        return MessageEventSnapshot(
            status=MessageStatus(record.status),
            events=tuple(
                self._build_message_event_record(event) for event in result.scalars()
            ),
        )

    async def start_next_queued_message(
        self,
        session: AsyncSession,
        *,
        session_id: str,
    ) -> MessageResponse | None:
        """Transition the next queued message to running, or mark the session idle."""
        session_record = await self._require_session_by_id(
            session,
            session_id=session_id,
            lock_for_update=True,
        )
        running_result = await session.execute(
            select(Message)
            .where(
                Message.session_id == session_id,
                Message.status == MessageStatus.RUNNING.value,
            )
            .order_by(Message.sequence_number.asc())
            .limit(1)
            .with_for_update()
        )
        running_message = running_result.scalar_one_or_none()
        if running_message is not None:
            return self._build_response(running_message)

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
        if message is None:
            if not await self._session_has_pending_work(session, session_id=session_id):
                await self._set_session_status(
                    session,
                    session_record=session_record,
                    status=SessionStatus.IDLE,
                )
                await session.commit()
            return None

        if session_record.status != SessionStatus.RUNNING.value:
            await self._set_session_status(
                session,
                session_record=session_record,
                status=SessionStatus.RUNNING,
            )
        message.status = MessageStatus.RUNNING.value
        if session_record.last_message_id == message.id:
            session_record.last_message_status = MessageStatus.RUNNING.value
        await self._append_session_event(
            session,
            session_id=session_id,
            message_id=message.id,
            event_type="message.status",
            data={
                "id": message.id,
                "status": MessageStatus.RUNNING.value,
                "attempt": message.attempt,
            },
        )
        await session.commit()
        return self._build_response(message)

    async def complete_processed_message(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        message_id: str,
        result: MessageProcessingResult,
    ) -> MessageResponse:
        """Store the terminal result for one message and update session state."""
        session_record = await self._require_session_by_id(
            session,
            session_id=session_id,
            lock_for_update=True,
        )
        message = await get_message(
            session,
            session_id=session_id,
            message_id=message_id,
            lock_for_update=True,
        )
        if message is None:
            raise MessageNotFoundError(
                f"Unknown message {message_id!r} for session {session_id!r}."
            )

        if message.status in {
            MessageStatus.COMPLETED.value,
            MessageStatus.FAILED.value,
        }:
            return self._build_response(message)

        completed_at = datetime.now(tz=UTC)
        terminal_status = (
            MessageStatus.COMPLETED.value
            if result.status == "completed"
            else MessageStatus.FAILED.value
        )
        message.status = terminal_status
        message.output = result.output
        message.completed_at = completed_at
        for event in result.events:
            await self._append_session_event(
                session,
                session_id=session_id,
                message_id=message.id,
                event_type=event.event_type,
                data=event.data,
                created_at=completed_at,
            )
        terminal_event_data: dict[str, object] = {
            "id": message.id,
            "status": terminal_status,
            "completed_at": completed_at.isoformat().replace("+00:00", "Z"),
        }
        if terminal_status == MessageStatus.FAILED.value and isinstance(
            result.output, dict
        ):
            error_detail = result.output.get("error")
            if error_detail is not None:
                terminal_event_data["error"] = error_detail
        await self._append_session_event(
            session,
            session_id=session_id,
            message_id=message.id,
            event_type=(
                "message.completed"
                if terminal_status == MessageStatus.COMPLETED.value
                else "message.failed"
            ),
            data=terminal_event_data,
            created_at=completed_at,
        )
        if session_record.last_message_id == message.id:
            session_record.last_message_status = terminal_status
        if not await self._session_has_pending_work(session, session_id=session_id):
            await self._set_session_status(
                session,
                session_record=session_record,
                status=SessionStatus.IDLE,
                created_at=completed_at,
            )
        await session.commit()
        return self._build_response(message)

    async def append_processing_events(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        message_id: str,
        events: tuple[MessageEventSpec, ...],
        commit: bool = True,
    ) -> list[MessageEventRecord]:
        """Append non-terminal processing events for one claimed message."""
        if not events:
            return []

        await self._require_session_by_id(
            session,
            session_id=session_id,
            lock_for_update=True,
        )
        message = await get_message(
            session,
            session_id=session_id,
            message_id=message_id,
            lock_for_update=True,
        )
        if message is None:
            raise MessageNotFoundError(
                f"Unknown message {message_id!r} for session {session_id!r}."
            )

        persisted: list[MessageEventRecord] = []
        for event in events:
            record = await self._append_session_event(
                session,
                session_id=session_id,
                message_id=message.id,
                event_type=event.event_type,
                data=event.data,
            )
            persisted.append(self._build_message_event_record(record))
        if commit:
            await session.commit()
        return persisted

    async def _create_message_record(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        parts: list[dict[str, Any]],
        metadata: dict[str, Any] | None,
    ) -> Message:
        now = datetime.now(tz=UTC)
        message = Message(
            id=generate_prefixed_id("msg"),
            session_id=session_id,
            sequence_number=await get_next_message_sequence_number(
                session,
                session_id=session_id,
            ),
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
        return message

    async def _set_session_status(
        self,
        session: AsyncSession,
        *,
        session_record: Session,
        status: SessionStatus,
        created_at: datetime | None = None,
        reason: str | None = None,
    ) -> None:
        if session_record.status == status.value:
            return
        session_record.status = status.value
        data: dict[str, Any] = {"status": status.value}
        if reason is not None:
            data["reason"] = reason
        await self._append_session_event(
            session,
            session_id=session_record.id,
            message_id=None,
            event_type=(
                "session.status_terminated"
                if status is SessionStatus.TERMINATED
                else f"session.status_{status.value}"
            ),
            data=data,
            created_at=created_at,
        )

    async def _validate_message_parts(
        self,
        session: AsyncSession,
        *,
        parts: list[dict[str, Any]],
        principal_id: str,
    ) -> None:
        for part in parts:
            if part.get("type") not in {"file", "image"}:
                continue
            file_id = part.get("file_id")
            if not isinstance(file_id, str) or not file_id.strip():
                raise ValueError("file_id must be a non-empty string.")
            lookup = await lookup_file_for_principal(
                session,
                file_id=file_id,
                principal_id=principal_id,
            )
            if lookup.record is not None:
                continue
            if not lookup.exists:
                raise FileNotFoundError(f"Unknown file {file_id!r}.")
            raise FileAccessError(
                f"Organization {principal_id!r} cannot access file {file_id!r}."
            )

    async def _require_accessible_session(
        self,
        session: AsyncSession,
        session_id: str,
        *,
        principal_id: str,
        lock_for_update: bool,
    ) -> Session:
        lookup = await lookup_session_for_principal(
            session,
            session_id=session_id,
            principal_id=principal_id,
            lock_for_update=lock_for_update,
        )
        if lookup.record is not None:
            return lookup.record
        if not lookup.exists:
            raise SessionNotFoundError(f"Unknown session {session_id!r}.")
        raise SessionAccessError(
            f"Organization {principal_id!r} cannot access session {session_id!r}."
        )

    async def _require_active_agent(
        self,
        session: AsyncSession,
        session_record: Session,
    ) -> None:
        agent = await session.get(Agent, session_record.agent_id, with_for_update=True)
        if agent is None or agent.deleted_at is not None:
            raise AgentDeletedError(
                f"Agent {session_record.agent_id!r} has been deleted; "
                f"session {session_record.id!r} is read-only."
            )

    async def _require_session_by_id(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        lock_for_update: bool,
    ) -> Session:
        record = await session.get(
            Session,
            session_id,
            with_for_update=lock_for_update,
        )
        if record is None:
            raise SessionNotFoundError(f"Unknown session {session_id!r}.")
        return record

    async def _get_message_record(
        self,
        session: AsyncSession,
        *,
        message_id: str,
        principal_id: str,
    ) -> Message:
        record = await get_message_by_id(session, message_id=message_id)
        if record is None:
            raise MessageNotFoundError(f"Unknown message {message_id!r}.")
        await self._require_accessible_session(
            session,
            record.session_id,
            principal_id=principal_id,
            lock_for_update=False,
        )
        return record

    async def _find_current_tool_call_requested_event(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        message_id: str,
        tool_call_id: str,
    ) -> SessionEvent | None:
        request_event = await self._find_latest_tool_call_requested_event(
            session,
            session_id=session_id,
            message_id=message_id,
        )
        if request_event is None:
            return None
        if request_event.data.get("tool_call_id") != tool_call_id:
            return None
        if self._tool_call_request_is_expired(request_event):
            return None
        if await self._tool_call_timed_out_after(
            session,
            session_id=session_id,
            message_id=message_id,
            tool_call_id=tool_call_id,
            after_sequence=request_event.sequence_number,
        ):
            return None
        return request_event

    async def _find_latest_tool_call_requested_event(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        message_id: str,
    ) -> SessionEvent | None:
        result = await session.execute(
            select(SessionEvent)
            .where(
                SessionEvent.session_id == session_id,
                SessionEvent.message_id == message_id,
                SessionEvent.event_type == "tool.call_requested",
            )
            .order_by(SessionEvent.sequence_number.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def _find_latest_tool_result_event(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        message_id: str,
        tool_call_id: str,
        after_sequence: int | None = None,
    ) -> SessionEvent | None:
        conditions = [
            SessionEvent.session_id == session_id,
            SessionEvent.message_id == message_id,
            SessionEvent.event_type == "tool.result",
        ]
        if after_sequence is not None:
            conditions.append(SessionEvent.sequence_number > after_sequence)
        result = await session.execute(
            select(SessionEvent)
            .where(*conditions)
            .order_by(SessionEvent.sequence_number.desc())
        )
        for event in result.scalars():
            if event.data.get("tool_call_id") == tool_call_id:
                return event
        return None

    async def _tool_call_timed_out_after(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        message_id: str,
        tool_call_id: str,
        after_sequence: int,
    ) -> bool:
        result = await session.execute(
            select(SessionEvent)
            .where(
                SessionEvent.session_id == session_id,
                SessionEvent.message_id == message_id,
                SessionEvent.event_type == "tool.call_timed_out",
                SessionEvent.sequence_number > after_sequence,
            )
            .order_by(SessionEvent.sequence_number.desc())
        )
        return any(
            event.data.get("tool_call_id") == tool_call_id for event in result.scalars()
        )

    @staticmethod
    def _tool_call_request_is_expired(event: SessionEvent) -> bool:
        expires_at = event.data.get("expires_at")
        if not isinstance(expires_at, str):
            return False
        try:
            parsed = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
        except ValueError:
            return True
        normalized = _normalize_utc(parsed)
        assert normalized is not None
        return datetime.now(tz=UTC) >= normalized

    async def _session_has_pending_work(
        self,
        session: AsyncSession,
        *,
        session_id: str,
    ) -> bool:
        pending = await session.scalar(
            select(Message.id)
            .where(
                Message.session_id == session_id,
                Message.status.in_(
                    [MessageStatus.QUEUED.value, MessageStatus.RUNNING.value]
                ),
            )
            .limit(1)
        )
        return pending is not None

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
    def _build_message_event_record(record: SessionEvent) -> MessageEventRecord:
        created_at = _normalize_utc(record.created_at)
        assert created_at is not None
        assert record.message_id is not None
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
    def _build_session_event_record(record: SessionEvent) -> SessionEventRecord:
        created_at = _normalize_utc(record.created_at)
        assert created_at is not None
        return SessionEventRecord(
            event_id=f"evt_{record.sequence_number}",
            session_id=record.session_id,
            message_id=record.message_id,
            sequence_number=record.sequence_number,
            event_type=record.event_type,
            data=dict(record.data),
            created_at=created_at,
        )

    async def _append_session_event(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        message_id: str | None,
        event_type: str,
        data: dict[str, Any],
        created_at: datetime | None = None,
    ) -> SessionEvent:
        event = SessionEvent(
            session_id=session_id,
            sequence_number=await get_next_session_event_sequence_number(
                session,
                session_id=session_id,
            ),
            message_id=message_id,
            event_type=event_type,
            data=data,
            created_at=created_at or datetime.now(tz=UTC),
        )
        session.add(event)
        await session.flush()
        return event
