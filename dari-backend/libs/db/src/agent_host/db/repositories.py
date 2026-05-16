"""Query helpers for shared application services."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Generic, Literal, TypeVar

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.domain import SourceSnapshotStatus
from agent_host.contracts.helpers.decimals import as_decimal

from .models import (
    Agent,
    CostEvent,
    File,
    Message,
    OrganizationCreditGrant,
    Session,
    SessionEvent,
    SourceSnapshot,
    StorageBinding,
    Version,
)


CostEventScope = Literal["organization", "agent", "session"]

RecordT = TypeVar("RecordT")


@dataclass(frozen=True, slots=True)
class AccessLookup(Generic[RecordT]):
    """Distinguish between missing rows and inaccessible rows."""

    exists: bool
    record: RecordT | None


async def get_agent_by_id(session: AsyncSession, agent_id: str) -> Agent | None:
    """Load one agent by primary key."""
    return await session.get(Agent, agent_id)


async def get_agent(session: AsyncSession, *, agent_id: str) -> Agent | None:
    """Load one agent by primary key."""
    return await get_agent_by_id(session, agent_id)


async def get_version_by_id(session: AsyncSession, version_id: str) -> Version | None:
    """Load one version by primary key."""
    return await session.get(Version, version_id)


async def get_version(session: AsyncSession, *, version_id: str) -> Version | None:
    """Load one version by primary key."""
    return await get_version_by_id(session, version_id)


async def get_source_snapshot_by_id(
    session: AsyncSession,
    source_snapshot_id: str,
) -> SourceSnapshot | None:
    """Load one source snapshot by primary key."""
    return await session.get(SourceSnapshot, source_snapshot_id)


async def get_source_snapshot(
    session: AsyncSession,
    *,
    source_snapshot_id: str,
) -> SourceSnapshot | None:
    """Load one source snapshot by primary key."""
    return await get_source_snapshot_by_id(session, source_snapshot_id)


async def get_storage_binding_by_id(
    session: AsyncSession,
    storage_binding_id: str,
) -> StorageBinding | None:
    """Load one storage binding by primary key."""
    return await session.get(StorageBinding, storage_binding_id)


async def get_storage_binding(
    session: AsyncSession,
    *,
    storage_binding_id: str,
) -> StorageBinding | None:
    """Load one storage binding by primary key."""
    return await get_storage_binding_by_id(session, storage_binding_id)


async def get_session_with_agent_by_id(
    session: AsyncSession,
    session_id: str,
    *,
    for_update: bool = False,
) -> tuple[Session, Agent] | None:
    """Load a session together with its owning agent."""
    statement = (
        select(Session, Agent)
        .join(Agent, Agent.id == Session.agent_id)
        .where(Session.id == session_id)
    )
    if for_update:
        statement = statement.with_for_update()

    result = await session.execute(statement)
    row = result.one_or_none()
    if row is None:
        return None
    return row[0], row[1]


async def get_session(
    session: AsyncSession,
    *,
    session_id: str,
    lock_for_update: bool = False,
) -> Session | None:
    """Load one session by primary key."""
    loaded = await get_session_with_agent_by_id(
        session,
        session_id,
        for_update=lock_for_update,
    )
    if loaded is None:
        return None
    record, _agent = loaded
    return record


async def get_message_by_session_and_id(
    session: AsyncSession,
    *,
    session_id: str,
    message_id: str,
    for_update: bool = False,
) -> Message | None:
    """Load one message scoped to a session."""
    statement = select(Message).where(
        Message.id == message_id,
        Message.session_id == session_id,
    )
    if for_update:
        statement = statement.with_for_update()

    result = await session.execute(statement)
    return result.scalar_one_or_none()


async def get_message(
    session: AsyncSession,
    *,
    session_id: str,
    message_id: str,
    lock_for_update: bool = False,
) -> Message | None:
    """Load one message scoped to a session."""
    return await get_message_by_session_and_id(
        session,
        session_id=session_id,
        message_id=message_id,
        for_update=lock_for_update,
    )


async def get_message_by_id(
    session: AsyncSession,
    *,
    message_id: str,
) -> Message | None:
    """Load one message by primary key."""
    return await session.get(Message, message_id)


async def get_file_by_id(session: AsyncSession, file_id: str) -> File | None:
    """Load one uploaded file by primary key."""
    return await session.get(File, file_id)


async def get_file(session: AsyncSession, *, file_id: str) -> File | None:
    """Load one uploaded file by primary key."""
    return await get_file_by_id(session, file_id)


async def get_next_message_sequence_number(
    session: AsyncSession,
    *,
    session_id: str,
) -> int:
    """Return the next sequence number for a message in a session."""
    current_max = await session.scalar(
        select(func.max(Message.sequence_number)).where(
            Message.session_id == session_id
        )
    )
    return 1 if current_max is None else int(current_max) + 1


async def get_next_session_event_sequence_number(
    session: AsyncSession,
    *,
    session_id: str,
) -> int:
    """Return the next sequence number for a session event."""
    current_max = await session.scalar(
        select(func.max(SessionEvent.sequence_number)).where(
            SessionEvent.session_id == session_id
        )
    )
    return 1 if current_max is None else int(current_max) + 1


async def lookup_agent_for_principal(
    session: AsyncSession,
    *,
    agent_id: str,
    principal_id: str,
    include_deleted: bool = False,
) -> AccessLookup[Agent]:
    """Load an agent and report whether it exists but is inaccessible."""
    agent = await get_agent(session, agent_id=agent_id)
    if agent is None:
        return AccessLookup(exists=False, record=None)
    if not include_deleted and agent.deleted_at is not None:
        return AccessLookup(exists=False, record=None)
    if agent.organization_id != principal_id:
        return AccessLookup(exists=True, record=None)
    return AccessLookup(exists=True, record=agent)


async def list_agents_for_organization(
    session: AsyncSession,
    *,
    organization_id: str,
) -> list[Agent]:
    """List non-deleted agents owned by an organization."""
    result = await session.execute(
        select(Agent)
        .where(
            Agent.organization_id == organization_id,
            Agent.deleted_at.is_(None),
        )
        .order_by(Agent.created_at.asc(), Agent.id.asc())
    )
    return list(result.scalars())


async def list_agents_by_normalized_name_for_organization(
    session: AsyncSession,
    *,
    organization_id: str,
    name_normalized: str,
) -> list[Agent]:
    """List non-deleted agents in an organization with a canonical name."""
    result = await session.execute(
        select(Agent)
        .where(
            Agent.organization_id == organization_id,
            Agent.name_normalized == name_normalized,
            Agent.deleted_at.is_(None),
        )
        .order_by(Agent.created_at.asc(), Agent.id.asc())
    )
    return list(result.scalars())


async def lookup_session_for_principal(
    session: AsyncSession,
    *,
    session_id: str,
    principal_id: str,
    lock_for_update: bool = False,
) -> AccessLookup[Session]:
    """Load a session and report whether it exists but is inaccessible."""
    loaded = await get_session_with_agent_by_id(
        session,
        session_id,
        for_update=lock_for_update,
    )
    if loaded is None:
        return AccessLookup(exists=False, record=None)

    record, _agent = loaded
    if record.organization_id != principal_id:
        return AccessLookup(exists=True, record=None)
    return AccessLookup(exists=True, record=record)


async def lookup_file_for_principal(
    session: AsyncSession,
    *,
    file_id: str,
    principal_id: str,
) -> AccessLookup[File]:
    """Load a file and report whether it exists but is inaccessible."""
    record = await get_file(session, file_id=file_id)
    if record is None:
        return AccessLookup(exists=False, record=None)
    if record.created_by_principal_id != principal_id:
        return AccessLookup(exists=True, record=None)
    return AccessLookup(exists=True, record=record)


async def lookup_source_snapshot_for_principal(
    session: AsyncSession,
    *,
    source_snapshot_id: str,
    principal_id: str,
) -> AccessLookup[SourceSnapshot]:
    """Load a source snapshot and report whether it exists but is inaccessible."""
    snapshot = await get_source_snapshot(
        session,
        source_snapshot_id=source_snapshot_id,
    )
    if snapshot is None:
        return AccessLookup(exists=False, record=None)
    if snapshot.organization_id != principal_id:
        return AccessLookup(exists=True, record=None)
    return AccessLookup(exists=True, record=snapshot)


async def lookup_storage_binding_by_name_for_principal(
    session: AsyncSession,
    *,
    organization_id: str,
    name: str,
    principal_id: str,
) -> AccessLookup[StorageBinding]:
    """Load a storage binding by name and report access."""
    record = await session.scalar(
        select(StorageBinding).where(
            StorageBinding.organization_id == organization_id,
            StorageBinding.name == name,
        )
    )
    if record is None:
        return AccessLookup(exists=False, record=None)
    if record.organization_id != principal_id:
        return AccessLookup(exists=True, record=None)
    return AccessLookup(exists=True, record=record)


async def lookup_storage_binding_for_principal(
    session: AsyncSession,
    *,
    storage_binding_id: str,
    principal_id: str,
) -> AccessLookup[StorageBinding]:
    """Load a storage binding and report whether it exists but is inaccessible."""
    record = await get_storage_binding(
        session,
        storage_binding_id=storage_binding_id,
    )
    if record is None:
        return AccessLookup(exists=False, record=None)
    if record.organization_id != principal_id:
        return AccessLookup(exists=True, record=None)
    return AccessLookup(exists=True, record=record)


async def get_referencing_version_id_for_source_snapshot(
    session: AsyncSession,
    *,
    source_snapshot_id: str,
) -> str | None:
    """Return one version ID that references the given source snapshot."""
    return await session.scalar(
        select(Version.id)
        .where(Version.source_snapshot_id == source_snapshot_id)
        .limit(1)
    )


@dataclass(frozen=True, slots=True)
class CostEventAggregateRow:
    """One (event_kind, provider) tally for a single cost-event scope."""

    event_kind: str
    provider: str
    count: int
    total_cost_usd: Decimal
    input_tokens: int
    cached_input_tokens: int
    reasoning_tokens: int
    output_tokens: int
    duration_ms: int


@dataclass(frozen=True, slots=True)
class ActiveCreditGrantSummary:
    """Active credit grants for one organization."""

    total_granted_usd: Decimal
    next_expiration_at: datetime | None


async def summarize_active_credit_grants(
    session: AsyncSession,
    *,
    organization_id: str,
    now: datetime,
) -> ActiveCreditGrantSummary:
    """Sum active credit grants and return the next upcoming expiration."""
    active_filter = (OrganizationCreditGrant.expires_at.is_(None)) | (
        OrganizationCreditGrant.expires_at > now
    )
    result = await session.execute(
        select(
            func.coalesce(func.sum(OrganizationCreditGrant.amount_usd), 0),
            func.min(OrganizationCreditGrant.expires_at),
        ).where(
            OrganizationCreditGrant.organization_id == organization_id,
            OrganizationCreditGrant.deleted_at.is_(None),
            active_filter,
        )
    )
    total, next_expiration = result.one()
    return ActiveCreditGrantSummary(
        total_granted_usd=as_decimal(total),
        next_expiration_at=next_expiration,
    )


async def aggregate_cost_events_by_scope(
    session: AsyncSession,
    *,
    scope: CostEventScope,
    scope_id: str,
    managed: bool | None = None,
) -> list[CostEventAggregateRow]:
    """Sum cost-event metrics grouped by (event_kind, provider) for one scope."""
    column = _COST_EVENT_SCOPE_COLUMNS[scope]
    filters = [column == scope_id]
    if managed is not None:
        filters.append(CostEvent.managed.is_(managed))
    result = await session.execute(
        select(
            CostEvent.event_kind,
            CostEvent.provider,
            func.count(CostEvent.id),
            func.coalesce(func.sum(CostEvent.total_cost_usd), 0),
            func.coalesce(func.sum(CostEvent.input_tokens), 0),
            func.coalesce(func.sum(CostEvent.cached_input_tokens), 0),
            func.coalesce(func.sum(CostEvent.reasoning_tokens), 0),
            func.coalesce(func.sum(CostEvent.output_tokens), 0),
            func.coalesce(func.sum(CostEvent.duration_ms), 0),
        )
        .where(*filters)
        .group_by(CostEvent.event_kind, CostEvent.provider)
    )
    return [
        CostEventAggregateRow(
            event_kind=row[0],
            provider=row[1],
            count=int(row[2]),
            total_cost_usd=as_decimal(row[3]),
            input_tokens=int(row[4]),
            cached_input_tokens=int(row[5]),
            reasoning_tokens=int(row[6]),
            output_tokens=int(row[7]),
            duration_ms=int(row[8]),
        )
        for row in result.all()
    ]


_COST_EVENT_SCOPE_COLUMNS = {
    "organization": CostEvent.organization_id,
    "agent": CostEvent.agent_id,
    "session": CostEvent.session_id,
}


async def list_expired_unreferenced_source_snapshots(
    session: AsyncSession,
    *,
    older_than: datetime,
) -> list[SourceSnapshot]:
    """List unreferenced pending or failed snapshots older than a cutoff."""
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
    result = await session.execute(statement)
    return list(result.scalars())
