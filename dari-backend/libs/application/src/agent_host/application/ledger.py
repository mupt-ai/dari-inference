"""Unified append-only session event ledger helpers."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import SessionEventRecord
from agent_host.db import Session, SessionEvent, get_next_session_event_sequence_number

from agent_host.contracts.helpers.datetimes import normalize_utc
from .errors import SessionNotFoundError

SessionEventSource = Literal["user", "platform", "pi", "webhook"]
SessionEventActorType = Literal[
    "user", "assistant", "tool", "system", "webhook", "runtime"
]


@dataclass(frozen=True, slots=True)
class SessionLedgerEventSpec:
    """One canonical event to append to the session ledger."""

    session_id: str
    event_type: str
    source: SessionEventSource
    actor_type: SessionEventActorType
    data: dict[str, Any]
    message_id: str | None = None
    actor_id: str | None = None
    dedup_key: str | None = None
    created_at: datetime | None = None


async def append_session_ledger_event(
    session: AsyncSession,
    spec: SessionLedgerEventSpec,
    *,
    lock_session: bool = True,
) -> tuple[SessionEvent, bool]:
    """Append one canonical event, returning ``(event, created)``.

    The session row is locked before deduplication and sequence allocation so all
    writers share one deterministic per-session ordering path.
    """
    if lock_session:
        session_record = await session.get(
            Session, spec.session_id, with_for_update=True
        )
        if session_record is None:
            raise SessionNotFoundError(f"Unknown session {spec.session_id!r}.")

    if spec.dedup_key is not None:
        existing = await session.scalar(
            select(SessionEvent).where(
                SessionEvent.session_id == spec.session_id,
                SessionEvent.dedup_key == spec.dedup_key,
            )
        )
        if existing is not None:
            return existing, False

    sequence_number = await get_next_session_event_sequence_number(
        session,
        session_id=spec.session_id,
    )
    event = SessionEvent(
        id=f"{spec.session_id}:evt_{sequence_number}",
        session_id=spec.session_id,
        sequence_number=sequence_number,
        message_id=spec.message_id,
        event_type=spec.event_type,
        source=spec.source,
        actor_type=spec.actor_type,
        actor_id=spec.actor_id,
        dedup_key=spec.dedup_key,
        data=dict(spec.data),
        created_at=spec.created_at or datetime.now(tz=UTC),
    )
    session.add(event)
    await session.flush()
    return event, True


def build_session_event_record(record: SessionEvent) -> SessionEventRecord:
    """Translate a DB ledger row into the application contract."""
    created_at = normalize_utc(record.created_at)
    if created_at is None:
        raise RuntimeError(f"Session event {record.id!r} is missing created_at.")
    return SessionEventRecord(
        event_id=record.id,
        session_id=record.session_id,
        message_id=record.message_id,
        sequence_number=record.sequence_number,
        event_type=record.event_type,
        source=record.source,
        actor_type=record.actor_type,
        actor_id=record.actor_id,
        data=dict(record.data),
        created_at=created_at,
    )
