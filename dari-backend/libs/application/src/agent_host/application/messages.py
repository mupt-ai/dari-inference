"""Application services for durable session messages and session events."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
import json
import logging
from typing import Any, Literal

from sqlalchemy import func, select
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
    Organization,
    Session,
    SessionEvent,
    get_message,
    get_message_by_id,
    get_next_message_sequence_number,
    lookup_file_for_principal,
    lookup_session_for_principal,
)
from agent_host.contracts.json_schema_validation import validate_json_schema_value
from agent_host.domain import MessageStatus, SessionStatus, generate_prefixed_id
from agent_host.observability import capture_async as capture_event

from agent_host.contracts.helpers.datetimes import normalize_utc
from .cost_events import CostEventService
from .ledger import (
    SessionLedgerEventSpec,
    append_session_ledger_event,
    build_session_event_record,
)
from .webhooks import AgentWebhookService
from .errors import (
    AgentDeletedError,
    FileAccessError,
    FileNotFoundError,
    MessageNotFoundError,
    OrganizationNotFoundError,
    OrganizationOutstandingMessageLimitExceededError,
    SessionAccessError,
    ToolResultConflictError,
    SessionNotFoundError,
)

logger = logging.getLogger("dari.application.messages")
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

    def __init__(
        self,
        cost_event_service: CostEventService,
        *,
        lifecycle_webhook_service: AgentWebhookService,
    ) -> None:
        self._cost_event_service = cost_event_service
        self._lifecycle_webhook_service = lifecycle_webhook_service

    async def send_session_events(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        principal_id: str,
        events: list[UserMessageEventRequest],
        idempotency_key: str | None = None,
    ) -> list[SessionEventRecord]:
        """Append user-facing events to a session and derive message records."""
        session_record = await self._require_accessible_session(
            session,
            session_id,
            principal_id=principal_id,
            lock_for_update=True,
        )
        if idempotency_key is not None:
            existing = await session.scalar(
                select(SessionEvent).where(
                    SessionEvent.session_id == session_id,
                    SessionEvent.dedup_key
                    == f"user.message:{principal_id}:{idempotency_key}",
                )
            )
            if existing is not None:
                await session.commit()
                return [build_session_event_record(existing)]

        await self._require_active_agent(session, session_record)
        await self._cost_event_service.ensure_organization_has_remaining_credit(
            session,
            organization_id=session_record.organization_id,
        )
        await self._ensure_organization_has_outstanding_message_capacity(
            session,
            organization_id=session_record.organization_id,
            requested_message_count=len(events),
        )

        persisted_events: list[SessionEventRecord] = []
        telemetry_events: list[tuple[str, int]] = []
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
                source="user",
                actor_type="user",
                actor_id=principal_id,
                dedup_key=(
                    f"user.message:{principal_id}:{idempotency_key}"
                    if idempotency_key is not None
                    else None
                ),
            )
            if user_event is None:
                raise RuntimeError("user.message event was not persisted.")
            persisted_events.append(build_session_event_record(user_event))
            telemetry_events.append((message.id, len(message.parts)))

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
                event_type="message.status_changed",
                data={
                    "message_id": message.id,
                    "from": None,
                    "to": MessageStatus.QUEUED.value,
                    "attempt": message.attempt,
                },
                source="platform",
                actor_type="system",
                dedup_key=f"message.status_changed:{message.id}:queued:{message.attempt}",
                created_at=message.created_at,
            )
            session_record.last_message_id = message.id
            session_record.last_message_status = MessageStatus.QUEUED.value

        organization_id = session_record.organization_id
        agent_id = session_record.agent_id
        version_id = session_record.version_id
        created_by_user_id = session_record.created_by_user_id
        await session.commit()
        for message_id, content_part_count in telemetry_events:
            await capture_event(
                "session.message_sent",
                distinct_id=created_by_user_id or principal_id,
                organization_id=organization_id,
                properties={
                    "session_id": session_id,
                    "message_id": message_id,
                    "agent_id": agent_id,
                    "version_id": version_id,
                    "content_part_count": content_part_count,
                },
            )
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

        Returns persisted events and whether the caller should wake the worker.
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
                    return [build_session_event_record(existing_result)], False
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
                    return [build_session_event_record(existing_result)], False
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
                return [build_session_event_record(existing_result)], True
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
                    f"tool.result_submitted failed output schema validation: {validation_error}"
                )

        persisted = await self._append_session_event(
            session,
            session_id=session_id,
            message_id=event.message_id,
            event_type="tool.result_submitted",
            data=new_data,
            source="webhook",
            actor_type="webhook",
            dedup_key=f"tool.result_submitted:{event.message_id}:{event.tool_call_id}",
        )
        if persisted is None:
            raise RuntimeError("tool.result_submitted event was not persisted.")
        await session.commit()
        return [build_session_event_record(persisted)], True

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
        return [build_session_event_record(event) for event in result.scalars()]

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
                build_session_event_record(event) for event in result.scalars()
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
            event_type="message.status_changed",
            data={
                "message_id": message.id,
                "from": MessageStatus.QUEUED.value,
                "to": MessageStatus.RUNNING.value,
                "attempt": message.attempt,
            },
            source="platform",
            actor_type="system",
            dedup_key=f"message.status_changed:{message.id}:running:{message.attempt}",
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
        previous_status = message.status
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
            "message_id": message.id,
            "from": previous_status,
            "to": terminal_status,
            "attempt": message.attempt,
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
            event_type="message.status_changed",
            data=terminal_event_data,
            source="platform",
            actor_type="system",
            dedup_key=f"message.status_changed:{message.id}:{terminal_status}:{message.attempt}",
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
        response = self._build_response(message)
        try:
            await self._lifecycle_webhook_service.deliver_lifecycle_event(
                session,
                session_id=session_id,
                message_id=response.id,
                terminal_status=terminal_status,
            )
        except Exception:
            logger.exception(
                "webhook.lifecycle_delivery_failed",
                extra={
                    "session_id": session_id,
                    "message_id": response.id,
                    "terminal_status": terminal_status,
                },
            )
        return response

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
            if record is not None:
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
        previous_status = session_record.status
        session_record.status = status.value
        data: dict[str, Any] = {"from": previous_status, "to": status.value}
        if reason is not None:
            data["reason"] = reason
        await self._append_session_event(
            session,
            session_id=session_record.id,
            message_id=None,
            event_type="session.status_changed",
            data=data,
            source="platform",
            actor_type="system",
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

    async def _ensure_organization_has_outstanding_message_capacity(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
        requested_message_count: int,
    ) -> None:
        organization = await session.get(
            Organization,
            organization_id,
            with_for_update=True,
        )
        if organization is None or organization.deleted_at is not None:
            raise OrganizationNotFoundError(
                f"Unknown organization {organization_id!r}."
            )
        outstanding = await session.scalar(
            select(func.count())
            .select_from(Message)
            .join(Session, Session.id == Message.session_id)
            .where(
                Session.organization_id == organization_id,
                Message.status.in_(
                    (
                        MessageStatus.QUEUED.value,
                        MessageStatus.RUNNING.value,
                        MessageStatus.WAITING_FOR_TOOL.value,
                    )
                ),
            )
        )
        outstanding_count = int(outstanding or 0)
        if (
            outstanding_count + requested_message_count
            > organization.outstanding_message_limit
        ):
            raise OrganizationOutstandingMessageLimitExceededError(
                organization_id=organization_id,
                limit=organization.outstanding_message_limit,
                outstanding=outstanding_count,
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
        if await self._tool_call_failed_after(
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
            SessionEvent.event_type == "tool.result_submitted",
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

    async def _tool_call_failed_after(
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
                SessionEvent.event_type == "tool.call_failed",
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
        normalized = normalize_utc(parsed)
        if normalized is None:
            raise RuntimeError(
                "tool call expiration timestamp could not be normalized."
            )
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
        created_at = normalize_utc(message.created_at)
        completed_at = normalize_utc(message.completed_at)
        if created_at is None:
            raise RuntimeError(f"Message {message.id!r} is missing created_at.")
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
        created_at = normalize_utc(record.created_at)
        if created_at is None:
            raise RuntimeError(f"Session event {record.id!r} is missing created_at.")
        if record.message_id is None:
            raise RuntimeError(f"Session event {record.id!r} is missing message_id.")
        return MessageEventRecord(
            event_id=record.id,
            message_id=record.message_id,
            session_id=record.session_id,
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
        source: str | None = None,
        actor_type: str | None = None,
        actor_id: str | None = None,
        dedup_key: str | None = None,
    ) -> SessionEvent | None:
        canonicalized = self._canonicalize_event(event_type, data)
        if canonicalized is None:
            return None
        canonical_type, canonical_data, canonical_source, canonical_actor = (
            canonicalized
        )
        if dedup_key is None:
            dedup_key = _default_dedup_key(
                session_id=session_id,
                message_id=message_id,
                event_type=canonical_type,
                data=canonical_data,
            )
        event, _created = await append_session_ledger_event(
            session,
            SessionLedgerEventSpec(
                session_id=session_id,
                message_id=message_id,
                event_type=canonical_type,
                source=source or canonical_source,
                actor_type=actor_type or canonical_actor,
                actor_id=actor_id,
                dedup_key=dedup_key,
                data=canonical_data,
                created_at=created_at,
            ),
            lock_session=False,
        )
        return event

    @staticmethod
    def _canonicalize_event(
        event_type: str,
        data: dict[str, Any],
    ) -> tuple[str, dict[str, Any], str, str] | None:
        if event_type in {"tool.result", "tool.result_submitted"}:
            return "tool.result_submitted", data, "webhook", "webhook"
        if event_type.startswith("pi."):
            return _canonicalize_pi_event(event_type, data)
        if event_type == "assistant.message_completed":
            return event_type, data, "platform", "assistant"
        if event_type == "tool.call_timed_out":
            canonical_data = {**data, "is_error": True, "reason": "timeout"}
            return "tool.call_failed", canonical_data, "platform", "tool"
        if event_type in {
            "tool.call_requested",
            "tool.call_failed",
            "tool.call_started",
            "tool.call_completed",
        }:
            return event_type, data, "platform", "tool"
        if event_type.startswith("webhook."):
            return event_type, data, "webhook", "webhook"
        if event_type == "user.message":
            return event_type, data, "user", "user"
        if event_type in {"session.status_changed", "message.status_changed"}:
            return event_type, data, "platform", "system"
        return None


def _default_dedup_key(
    *,
    session_id: str,
    message_id: str | None,
    event_type: str,
    data: dict[str, Any],
) -> str | None:
    tool_call_id = data.get("tool_call_id") or data.get("toolCallId")
    if event_type in {
        "tool.call_requested",
        "tool.call_started",
        "tool.call_completed",
        "tool.call_failed",
    } and isinstance(tool_call_id, str):
        return f"{event_type}:{message_id}:{tool_call_id}"
    if event_type == "message.status_changed":
        status = data.get("to") or data.get("status")
        attempt = data.get("attempt")
        event_message_id = message_id or data.get("message_id")
        if isinstance(status, str) and isinstance(event_message_id, str):
            return f"message.status_changed:{event_message_id}:{status}:{attempt}"
    if event_type == "assistant.message_completed":
        payload = json.dumps(data, sort_keys=True, default=str)
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        return f"{event_type}:{session_id}:{message_id}:{digest}"
    if event_type == "tool.result_submitted":
        if isinstance(tool_call_id, str):
            return f"tool.result_submitted:{message_id}:{tool_call_id}"
        payload = json.dumps(data, sort_keys=True, default=str)
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        return f"{event_type}:{session_id}:{message_id}:{digest}"
    return None


def _canonicalize_pi_event(
    event_type: str,
    data: dict[str, Any],
) -> tuple[str, dict[str, Any], str, str] | None:
    raw = dict(data)
    if event_type == "pi.message_end":
        message = raw.get("message")
        if isinstance(message, dict) and message.get("role") == "assistant":
            return (
                "assistant.message_completed",
                {
                    "content": message.get("content")
                    if isinstance(message.get("content"), list)
                    else [],
                },
                "pi",
                "assistant",
            )
        if isinstance(message, dict) and message.get("role") == "toolResult":
            is_error = bool(message.get("isError"))
            return (
                "tool.call_failed" if is_error else "tool.call_completed",
                {
                    "tool_call_id": message.get("toolCallId"),
                    "tool_name": message.get("toolName"),
                    "result": message,
                    "is_error": is_error,
                },
                "pi",
                "tool",
            )
    if event_type == "pi.tool_execution_end":
        is_error = bool(raw.get("isError"))
        result = raw.get("result")
        return (
            "tool.call_failed" if is_error else "tool.call_completed",
            {
                "tool_call_id": raw.get("toolCallId"),
                "tool_name": raw.get("toolName"),
                "result": result,
                "is_error": is_error,
            },
            "pi",
            "tool",
        )
    if event_type == "pi.agent_end":
        messages = raw.get("messages")
        if isinstance(messages, list):
            for message in reversed(messages):
                if not isinstance(message, dict):
                    continue
                if message.get("role") != "assistant":
                    continue
                content = message.get("content")
                if isinstance(content, list):
                    return (
                        "assistant.message_completed",
                        {"content": content},
                        "pi",
                        "assistant",
                    )
    return None
