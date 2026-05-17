"""Application service for grouped session creation and tracking."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
import logging
from typing import Iterable, Protocol

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import (
    CreateSessionBatchItemPayload,
    CreateSessionBatchPayload,
    CreateSessionBatchResponseBody,
    SessionBatchCountsBody,
    SessionBatchResponseBody,
    SessionBatchSessionBody,
    UserMessageEventRequest,
)
from agent_host.db import Message, Session, SessionBatch, SessionBatchItem
from agent_host.domain import (
    MessageStatus,
    SessionBatchStatus,
    SessionStatus,
    generate_prefixed_id,
)

from .errors import (
    ExpectedUserError,
    SessionBatchAccessError,
    SessionBatchNotFoundError,
)
from .messages import MessageService
from .sessions import SessionService


logger = logging.getLogger("dari.application.session_batches")


class _BatchLifecycleWebhookService(Protocol):
    async def deliver_batch_lifecycle_event(
        self,
        session: AsyncSession,
        *,
        batch_id: str,
    ) -> None: ...


@dataclass(frozen=True, slots=True)
class CreateBatchOutcome:
    """Create result plus sessions whose workflows should be started."""

    response: CreateSessionBatchResponseBody
    sessions_to_start: tuple[str, ...]


class SessionBatchService:
    """Create and report on batches of sessions."""

    def __init__(
        self,
        *,
        session_service: SessionService,
        message_service: MessageService,
        lifecycle_webhook_service: _BatchLifecycleWebhookService | None = None,
    ) -> None:
        self._session_service = session_service
        self._message_service = message_service
        self._lifecycle_webhook_service = lifecycle_webhook_service

    async def create_batch(
        self,
        session: AsyncSession,
        payload: CreateSessionBatchPayload,
        *,
        principal_id: str,
        user_id: str | None = None,
    ) -> CreateBatchOutcome:
        """Create all requested sessions and enqueue their first user messages.

        Batch creation uses partial-failure semantics: each item is attempted in
        input order. Failed items are recorded with an error and successful items
        keep their sessions. A repeated idempotency key returns the original
        batch without creating duplicate sessions.
        """
        if payload.idempotency_key is not None:
            existing = await self._lookup_by_idempotency_key(
                session,
                principal_id=principal_id,
                idempotency_key=payload.idempotency_key,
            )
            if existing is not None:
                response = await self._build_create_batch_response(session, existing.id)
                return CreateBatchOutcome(response=response, sessions_to_start=())

        now = datetime.now(tz=UTC)
        batch_id = generate_prefixed_id("batch")
        batch = SessionBatch(
            id=batch_id,
            organization_id=principal_id,
            idempotency_key=payload.idempotency_key,
            status=SessionBatchStatus.QUEUED.value,
            created_by_user_id=user_id,
            created_at=now,
        )
        session.add(batch)
        for index, item in enumerate(payload.items):
            session.add(
                SessionBatchItem(
                    id=generate_prefixed_id("bitem"),
                    batch_id=batch_id,
                    item_index=index,
                    session_id=None,
                    agent_id=item.agent_id,
                    version_id=item.version_id,
                    llm_id=item.llm_id,
                    metadata_json=dict(item.metadata or {}),
                    status=SessionBatchStatus.QUEUED.value,
                    error=None,
                )
            )
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            if payload.idempotency_key is None:
                raise
            existing = await self._lookup_by_idempotency_key(
                session,
                principal_id=principal_id,
                idempotency_key=payload.idempotency_key,
            )
            if existing is None:
                raise
            response = await self._build_create_batch_response(session, existing.id)
            return CreateBatchOutcome(response=response, sessions_to_start=())

        sessions_to_start: list[str] = []
        for index, item in enumerate(payload.items):
            await self._create_session_for_batch_item(
                session,
                batch_id=batch_id,
                index=index,
                item=item,
                principal_id=principal_id,
                user_id=user_id,
                sessions_to_start=sessions_to_start,
            )

        batch_status = await self._derive_batch_status(session, batch_id)
        await session.execute(
            update(SessionBatch)
            .where(SessionBatch.id == batch_id)
            .values(status=batch_status)
        )
        await session.commit()
        await self._deliver_terminal_batch_lifecycle_event(
            session,
            batch_id=batch_id,
            batch_status=batch_status,
        )
        response = await self._build_create_batch_response(session, batch_id)
        return CreateBatchOutcome(
            response=response,
            sessions_to_start=tuple(sessions_to_start),
        )

    async def get_batch(
        self,
        session: AsyncSession,
        batch_id: str,
        *,
        principal_id: str,
    ) -> SessionBatchResponseBody:
        """Return current aggregate status for one visible batch."""
        batch = await self._require_accessible_batch(
            session,
            batch_id,
            principal_id=principal_id,
        )
        return await self._build_batch_status_response(session, batch.id)

    async def _create_session_for_batch_item(
        self,
        session: AsyncSession,
        *,
        batch_id: str,
        index: int,
        item: CreateSessionBatchItemPayload,
        principal_id: str,
        user_id: str | None,
        sessions_to_start: list[str],
    ) -> None:
        metadata = dict(item.metadata or {})

        try:
            created = await self._session_service.create_session(
                session=session,
                agent_id=item.agent_id,
                principal_id=principal_id,
                user_id=user_id,
                version_id=item.version_id,
                runtime_secrets=item.secrets,
                llm_id=item.llm_id,
                metadata=metadata,
            )
            batch_item = await self._require_batch_item(
                session,
                batch_id=batch_id,
                index=index,
            )
            batch_item.session_id = created.id
            batch_item.agent_id = created.agent_id
            batch_item.version_id = created.version_id
            batch_item.llm_id = created.llm_id
            batch_item.metadata_json = metadata
            batch_item.status = SessionBatchStatus.QUEUED.value
            batch_item.error = None
            await session.commit()

            await self._message_service.send_session_events(
                session,
                session_id=created.id,
                principal_id=principal_id,
                events=[
                    UserMessageEventRequest(
                        content=[part.model_dump() for part in item.message.content],
                        metadata=item.message.metadata,
                    )
                ],
                idempotency_key=f"{batch_id}:{index}:initial-message",
            )
            batch_item = await self._require_batch_item(
                session,
                batch_id=batch_id,
                index=index,
            )
            batch_item.status = SessionBatchStatus.QUEUED.value
            batch_item.error = None
            await session.commit()
            sessions_to_start.append(created.id)
        except ExpectedUserError as exc:
            await session.rollback()
            batch_item = await self._get_batch_item(
                session,
                batch_id=batch_id,
                index=index,
            )
            if batch_item is None:
                batch_item = SessionBatchItem(
                    id=generate_prefixed_id("bitem"),
                    batch_id=batch_id,
                    item_index=index,
                    session_id=None,
                    agent_id=item.agent_id,
                    version_id=item.version_id,
                    llm_id=item.llm_id,
                    metadata_json=metadata,
                    status=SessionBatchStatus.FAILED.value,
                    error=str(exc),
                )
                session.add(batch_item)
            else:
                batch_item.status = SessionBatchStatus.FAILED.value
                batch_item.error = str(exc)
            await session.commit()

    async def _get_batch_item(
        self,
        session: AsyncSession,
        *,
        batch_id: str,
        index: int,
    ) -> SessionBatchItem | None:
        return await session.scalar(
            select(SessionBatchItem).where(
                SessionBatchItem.batch_id == batch_id,
                SessionBatchItem.item_index == index,
            )
        )

    async def _require_batch_item(
        self,
        session: AsyncSession,
        *,
        batch_id: str,
        index: int,
    ) -> SessionBatchItem:
        batch_item = await self._get_batch_item(
            session,
            batch_id=batch_id,
            index=index,
        )
        if batch_item is None:
            raise RuntimeError(
                f"Session batch item missing for batch {batch_id!r} index {index}."
            )
        return batch_item

    async def _deliver_terminal_batch_lifecycle_event(
        self,
        session: AsyncSession,
        *,
        batch_id: str,
        batch_status: str,
    ) -> None:
        if self._lifecycle_webhook_service is None:
            return
        if batch_status not in {
            SessionBatchStatus.COMPLETED.value,
            SessionBatchStatus.FAILED.value,
            SessionBatchStatus.PARTIAL_FAILED.value,
        }:
            return
        try:
            await self._lifecycle_webhook_service.deliver_batch_lifecycle_event(
                session,
                batch_id=batch_id,
            )
        except Exception:
            logger.exception(
                "webhook.batch_lifecycle_delivery_failed",
                extra={"batch_id": batch_id, "batch_status": batch_status},
            )

    async def _lookup_by_idempotency_key(
        self,
        session: AsyncSession,
        *,
        principal_id: str,
        idempotency_key: str,
    ) -> SessionBatch | None:
        return await session.scalar(
            select(SessionBatch).where(
                SessionBatch.organization_id == principal_id,
                SessionBatch.idempotency_key == idempotency_key,
            )
        )

    async def _require_accessible_batch(
        self,
        session: AsyncSession,
        batch_id: str,
        *,
        principal_id: str,
    ) -> SessionBatch:
        batch = await session.get(SessionBatch, batch_id)
        if batch is None:
            raise SessionBatchNotFoundError(f"Unknown session batch {batch_id!r}.")
        if batch.organization_id != principal_id:
            raise SessionBatchAccessError(
                f"Organization {principal_id!r} cannot access session batch {batch_id!r}."
            )
        return batch

    async def _build_create_batch_response(
        self,
        session: AsyncSession,
        batch_id: str,
    ) -> CreateSessionBatchResponseBody:
        sessions = await self._build_session_entries(session, batch_id)
        status = _derive_batch_status_from_entries(sessions)
        return CreateSessionBatchResponseBody(
            batch_id=batch_id,
            status=status,
            sessions=sessions,
        )

    async def _build_batch_status_response(
        self,
        session: AsyncSession,
        batch_id: str,
    ) -> SessionBatchResponseBody:
        sessions = await self._build_session_entries(session, batch_id)
        status = _derive_batch_status_from_entries(sessions)
        counts = _count_entries(sessions)
        return SessionBatchResponseBody(
            batch_id=batch_id,
            status=status,
            counts=counts,
            sessions=sessions,
        )

    async def _build_session_entries(
        self,
        session: AsyncSession,
        batch_id: str,
    ) -> list[SessionBatchSessionBody]:
        result = await session.execute(
            select(SessionBatchItem, Session)
            .outerjoin(Session, Session.id == SessionBatchItem.session_id)
            .where(SessionBatchItem.batch_id == batch_id)
            .order_by(SessionBatchItem.item_index.asc())
        )
        entries: list[SessionBatchSessionBody] = []
        for item, session_record in result.all():
            status, last_message_status = await self._derive_item_status(
                session,
                item,
                session_record,
            )
            entries.append(
                SessionBatchSessionBody(
                    index=item.item_index,
                    session_id=item.session_id,
                    status=status,
                    last_message_status=last_message_status,
                    agent_id=item.agent_id,
                    version_id=(
                        session_record.version_id
                        if session_record is not None
                        else item.version_id
                    ),
                    llm_id=(
                        session_record.llm_id
                        if session_record is not None
                        else item.llm_id
                    ),
                    metadata=_batch_item_metadata(item, session_record),
                    transcript_url=(
                        None
                        if item.session_id is None
                        else f"/v1/sessions/{item.session_id}/transcript"
                    ),
                    error=item.error,
                )
            )
        return entries

    async def _derive_item_status(
        self,
        session: AsyncSession,
        item: SessionBatchItem,
        session_record: Session | None,
    ) -> tuple[str, str | None]:
        if item.status == SessionBatchStatus.FAILED.value and session_record is None:
            return SessionBatchStatus.FAILED.value, None
        if session_record is None:
            return item.status, None
        last_message_status = session_record.last_message_status
        if last_message_status is None and session_record.last_message_id is not None:
            message = await session.get(Message, session_record.last_message_id)
            last_message_status = None if message is None else message.status
        status = _session_to_batch_item_status(session_record, last_message_status)
        if (
            item.status == SessionBatchStatus.FAILED.value
            and status != SessionBatchStatus.COMPLETED.value
        ):
            return SessionBatchStatus.FAILED.value, last_message_status
        return status, last_message_status

    async def _derive_batch_status(
        self,
        session: AsyncSession,
        batch_id: str,
    ) -> str:
        return _derive_batch_status_from_entries(
            await self._build_session_entries(session, batch_id)
        )


def _batch_item_metadata(
    item: SessionBatchItem,
    session_record: Session | None,
) -> dict[str, str]:
    if session_record is not None and session_record.metadata_json is not None:
        return dict(session_record.metadata_json)
    return dict(item.metadata_json or {})


def _session_to_batch_item_status(
    session_record: Session,
    last_message_status: str | None,
) -> str:
    if last_message_status == MessageStatus.COMPLETED.value:
        return SessionBatchStatus.COMPLETED.value
    if last_message_status == MessageStatus.FAILED.value:
        return SessionBatchStatus.FAILED.value
    if last_message_status == MessageStatus.QUEUED.value:
        return SessionBatchStatus.QUEUED.value
    if last_message_status in {
        MessageStatus.RUNNING.value,
        MessageStatus.WAITING_FOR_TOOL.value,
    }:
        return SessionBatchStatus.RUNNING.value
    if session_record.status == SessionStatus.RUNNING.value:
        return SessionBatchStatus.RUNNING.value
    return SessionBatchStatus.QUEUED.value


def _derive_batch_status_from_entries(
    entries: Iterable[SessionBatchSessionBody],
) -> str:
    statuses = [entry.status for entry in entries]
    if not statuses:
        return SessionBatchStatus.QUEUED.value
    failed_count = statuses.count(SessionBatchStatus.FAILED.value)
    completed_count = statuses.count(SessionBatchStatus.COMPLETED.value)
    if completed_count == len(statuses):
        return SessionBatchStatus.COMPLETED.value
    if failed_count == len(statuses):
        return SessionBatchStatus.FAILED.value
    if failed_count:
        return SessionBatchStatus.PARTIAL_FAILED.value
    if all(status == SessionBatchStatus.QUEUED.value for status in statuses):
        return SessionBatchStatus.QUEUED.value
    return SessionBatchStatus.RUNNING.value


def _count_entries(
    entries: Iterable[SessionBatchSessionBody],
) -> SessionBatchCountsBody:
    counts = SessionBatchCountsBody()
    for entry in entries:
        if entry.status == SessionBatchStatus.QUEUED.value:
            counts.queued += 1
        elif entry.status == SessionBatchStatus.RUNNING.value:
            counts.running += 1
        elif entry.status == SessionBatchStatus.COMPLETED.value:
            counts.completed += 1
        elif entry.status == SessionBatchStatus.FAILED.value:
            counts.failed += 1
    return counts
