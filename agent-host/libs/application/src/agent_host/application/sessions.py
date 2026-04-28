"""Application services for session resources."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Protocol

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import (
    AgentResponseBody,
    AgentSessionSummaryResponseBody,
    AgentSessionsResponseBody,
    SessionResponseBody,
)
from agent_host.db import (
    Agent,
    Message,
    Session,
    StorageBinding,
    lookup_agent_for_principal,
    lookup_session_for_principal,
    lookup_storage_binding_for_principal,
)
from agent_host.domain import (
    MessageStatus,
    SessionStatus,
    StorageBindingProvider,
    generate_prefixed_id,
)

from .errors import (
    AgentAccessError,
    AgentNotFoundError,
    SessionAccessError,
    SessionNotFoundError,
    StorageBindingAccessError,
    StorageBindingNotFoundError,
    StorageBindingValidationError,
)
from .storage_bindings import validate_storage_binding_service_account_key_credential


class _OrganizationCredentialResolver(Protocol):
    async def resolve_one(
        self,
        organization_id: str,
        name: str,
        *,
        touch_last_used: bool = True,
    ): ...


class SessionService:
    """Create and fetch durable session records."""

    def __init__(
        self,
        *,
        credential_resolver: _OrganizationCredentialResolver | None = None,
    ) -> None:
        self._credential_resolver = credential_resolver

    async def create_session(
        self,
        session: AsyncSession,
        agent_id: str,
        *,
        principal_id: str,
        user_id: str | None = None,
        storage_binding_id: str | None = None,
    ) -> SessionResponseBody:
        """Create a session pinned to the agent version active right now."""
        agent = await self.require_accessible_agent(
            session,
            agent_id,
            principal_id=principal_id,
        )
        if agent.active_version_id is None:
            raise RuntimeError(f"Agent {agent.id!r} does not have an active version.")

        storage_binding = await self._require_accessible_storage_binding(
            session,
            storage_binding_id=storage_binding_id,
            principal_id=principal_id,
        )

        created_at = datetime.now(tz=UTC)
        created = Session(
            id=generate_prefixed_id("sess"),
            organization_id=principal_id,
            agent_id=agent.id,
            version_id=agent.active_version_id,
            storage_binding_id=(
                None if storage_binding is None else storage_binding.id
            ),
            created_by_user_id=user_id,
            status=SessionStatus.IDLE.value,
            last_message_id=None,
            last_message_status=None,
            created_at=created_at,
        )
        session.add(created)
        await session.commit()

        return self._build_response(created)

    async def list_agent_sessions(
        self,
        session: AsyncSession,
        agent_id: str,
        *,
        principal_id: str,
    ) -> AgentSessionsResponseBody:
        """Return session summaries for one accessible agent."""
        agent = await self.require_accessible_agent(
            session,
            agent_id,
            principal_id=principal_id,
        )
        message_counts = (
            select(
                Message.session_id,
                func.count(Message.id).label("message_count"),
            )
            .group_by(Message.session_id)
            .subquery()
        )
        result = await session.execute(
            select(
                Session,
                func.coalesce(message_counts.c.message_count, 0).label("message_count"),
            )
            .outerjoin(message_counts, message_counts.c.session_id == Session.id)
            .where(
                Session.organization_id == principal_id,
                Session.agent_id == agent.id,
            )
            .order_by(Session.created_at.desc(), Session.id.desc())
        )

        return AgentSessionsResponseBody(
            agent=self._build_agent_response(agent),
            sessions=[
                AgentSessionSummaryResponseBody(
                    id=record.id,
                    message_count=int(message_count),
                )
                for record, message_count in result.all()
            ],
        )

    async def get_session(
        self,
        session: AsyncSession,
        session_id: str,
        *,
        principal_id: str,
    ) -> SessionResponseBody:
        """Return the canonical session record visible to the caller."""
        record = await self.require_accessible_session(
            session,
            session_id,
            principal_id=principal_id,
        )
        return self._build_response(record)

    @staticmethod
    async def require_accessible_agent(
        session: AsyncSession,
        agent_id: str,
        *,
        principal_id: str,
    ) -> Agent:
        lookup = await lookup_agent_for_principal(
            session,
            agent_id=agent_id,
            principal_id=principal_id,
        )
        if lookup.record is not None:
            return lookup.record
        if not lookup.exists:
            raise AgentNotFoundError(f"Unknown agent {agent_id!r}.")
        raise AgentAccessError(
            f"Organization {principal_id!r} cannot access agent {agent_id!r}."
        )

    async def _require_accessible_storage_binding(
        self,
        session: AsyncSession,
        *,
        storage_binding_id: str | None,
        principal_id: str,
    ) -> StorageBinding | None:
        if storage_binding_id is None:
            return None

        lookup = await lookup_storage_binding_for_principal(
            session,
            storage_binding_id=storage_binding_id,
            principal_id=principal_id,
        )
        if lookup.record is not None:
            binding = lookup.record
            if binding.deleted_at is not None:
                raise StorageBindingNotFoundError(
                    f"Unknown storage binding {storage_binding_id!r}."
                )
            if binding.provider != StorageBindingProvider.GCS:
                raise StorageBindingValidationError(
                    f"Storage binding provider {binding.provider.value!r} is not supported yet."
                )
            if self._credential_resolver is None:
                raise RuntimeError(
                    "SessionService credential_resolver is not configured."
                )
            await validate_storage_binding_service_account_key_credential(
                credential_resolver=self._credential_resolver,
                organization_id=binding.organization_id,
                credential_name=binding.service_account_key_credential_name,
            )
            return binding
        if not lookup.exists:
            raise StorageBindingNotFoundError(
                f"Unknown storage binding {storage_binding_id!r}."
            )
        raise StorageBindingAccessError(
            f"Organization {principal_id!r} cannot access storage binding {storage_binding_id!r}."
        )

    async def require_accessible_session(
        self,
        session: AsyncSession,
        session_id: str,
        *,
        principal_id: str,
    ) -> Session:
        lookup = await lookup_session_for_principal(
            session,
            session_id=session_id,
            principal_id=principal_id,
        )
        if lookup.record is not None:
            return lookup.record
        if not lookup.exists:
            raise SessionNotFoundError(f"Unknown session {session_id!r}.")
        raise SessionAccessError(
            f"Organization {principal_id!r} cannot access session {session_id!r}."
        )

    @staticmethod
    def _build_response(record: Session) -> SessionResponseBody:
        created_at = record.created_at
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=UTC)

        last_message_status = None
        if record.last_message_status is not None:
            last_message_status = MessageStatus(record.last_message_status)

        return SessionResponseBody(
            id=record.id,
            agent_id=record.agent_id,
            version_id=record.version_id,
            storage_binding_id=record.storage_binding_id,
            status=SessionStatus(record.status),
            last_message_id=record.last_message_id,
            last_message_status=last_message_status,
            created_at=created_at,
        )

    @staticmethod
    def _build_agent_response(record: Agent) -> AgentResponseBody:
        created_at = record.created_at
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=UTC)

        deleted_at = record.deleted_at
        if deleted_at is not None and deleted_at.tzinfo is None:
            deleted_at = deleted_at.replace(tzinfo=UTC)

        return AgentResponseBody(
            id=record.id,
            name=record.name,
            active_version_id=record.active_version_id,
            created_at=created_at,
            deleted_at=deleted_at,
        )
