"""Shared persistence lookups for Agent Host resources."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Generic, TypeVar

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.domain import SourceSnapshotStatus

from .models import Agent, Message, Session, SourceSnapshot, Version

_RecordT = TypeVar("_RecordT")


@dataclass(frozen=True, slots=True)
class AccessLookup(Generic[_RecordT]):
    """Outcome for a principal-scoped lookup."""

    record: _RecordT | None
    exists: bool

    @property
    def is_accessible(self) -> bool:
        """Return whether the lookup resolved to an accessible record."""
        return self.record is not None

    @classmethod
    def found(cls, record: _RecordT) -> AccessLookup[_RecordT]:
        """Build a successful lookup result."""
        return cls(record=record, exists=True)

    @classmethod
    def inaccessible(cls) -> AccessLookup[_RecordT]:
        """Build a result for an existing but inaccessible record."""
        return cls(record=None, exists=True)

    @classmethod
    def missing(cls) -> AccessLookup[_RecordT]:
        """Build a result for a missing record."""
        return cls(record=None, exists=False)


async def get_agent(
    session: AsyncSession,
    *,
    agent_id: str,
) -> Agent | None:
    """Return one agent by id."""
    return await session.get(Agent, agent_id)


async def lookup_agent_for_principal(
    session: AsyncSession,
    *,
    agent_id: str,
    principal_id: str,
) -> AccessLookup[Agent]:
    """Return an agent only when it is owned by the supplied principal."""
    record = await session.scalar(
        select(Agent).where(
            Agent.id == agent_id,
            Agent.owner_principal_id == principal_id,
        )
    )
    if record is not None:
        return AccessLookup.found(record)
    if await get_agent(session, agent_id=agent_id) is None:
        return AccessLookup.missing()
    return AccessLookup.inaccessible()


async def get_session(
    session: AsyncSession,
    *,
    session_id: str,
    lock_for_update: bool = False,
) -> Session | None:
    """Return one session by id."""
    statement = select(Session).where(Session.id == session_id)
    if lock_for_update:
        statement = statement.with_for_update()
    return await session.scalar(statement)


async def lookup_session_for_principal(
    session: AsyncSession,
    *,
    session_id: str,
    principal_id: str,
    lock_for_update: bool = False,
) -> AccessLookup[Session]:
    """Return a session only when its agent is visible to the principal."""
    statement = (
        select(Session)
        .join(Agent, Agent.id == Session.agent_id)
        .where(
            Session.id == session_id,
            Agent.owner_principal_id == principal_id,
        )
    )
    if lock_for_update:
        statement = statement.with_for_update()
    record = await session.scalar(statement)
    if record is not None:
        return AccessLookup.found(record)
    if await get_session(session, session_id=session_id) is None:
        return AccessLookup.missing()
    return AccessLookup.inaccessible()


async def get_message(
    session: AsyncSession,
    *,
    session_id: str,
    message_id: str,
    lock_for_update: bool = False,
) -> Message | None:
    """Return one session-scoped message by id."""
    statement = select(Message).where(
        Message.id == message_id,
        Message.session_id == session_id,
    )
    if lock_for_update:
        statement = statement.with_for_update()
    return await session.scalar(statement)


async def get_next_message_sequence_number(
    session: AsyncSession,
    *,
    session_id: str,
) -> int:
    """Return the next FIFO sequence number for one session."""
    current_max = await session.scalar(
        select(func.max(Message.sequence_number)).where(
            Message.session_id == session_id
        )
    )
    return 1 if current_max is None else int(current_max) + 1


async def get_source_snapshot(
    session: AsyncSession,
    *,
    source_snapshot_id: str,
) -> SourceSnapshot | None:
    """Return one source snapshot by id."""
    return await session.get(SourceSnapshot, source_snapshot_id)


async def lookup_source_snapshot_for_principal(
    session: AsyncSession,
    *,
    source_snapshot_id: str,
    principal_id: str,
) -> AccessLookup[SourceSnapshot]:
    """Return a source snapshot only when it belongs to the principal."""
    record = await session.scalar(
        select(SourceSnapshot).where(
            SourceSnapshot.id == source_snapshot_id,
            SourceSnapshot.created_by_principal_id == principal_id,
        )
    )
    if record is not None:
        return AccessLookup.found(record)
    if (
        await get_source_snapshot(session, source_snapshot_id=source_snapshot_id)
        is None
    ):
        return AccessLookup.missing()
    return AccessLookup.inaccessible()


async def list_expired_unreferenced_source_snapshots(
    session: AsyncSession,
    *,
    older_than: datetime,
) -> list[SourceSnapshot]:
    """Return pending or failed snapshots older than the supplied cutoff."""
    statement = (
        select(SourceSnapshot)
        .outerjoin(
            Version,
            Version.source_snapshot_id == SourceSnapshot.id,
        )
        .where(
            SourceSnapshot.status.in_(
                [
                    SourceSnapshotStatus.PENDING_UPLOAD,
                    SourceSnapshotStatus.FAILED,
                ]
            ),
            SourceSnapshot.created_at < older_than,
            Version.id.is_(None),
        )
    )
    result = await session.scalars(statement)
    return list(result)


async def get_referencing_version_id_for_source_snapshot(
    session: AsyncSession,
    *,
    source_snapshot_id: str,
) -> str | None:
    """Return the id of one version referencing the supplied snapshot."""
    return await session.scalar(
        select(Version.id)
        .where(Version.source_snapshot_id == source_snapshot_id)
        .limit(1)
    )


async def get_version(
    session: AsyncSession,
    *,
    version_id: str,
) -> Version | None:
    """Return one version by id."""
    return await session.get(Version, version_id)
