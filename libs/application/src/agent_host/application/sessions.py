"""Application services for session resources."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import SessionResponseBody
from agent_host.db import (
    Agent,
    Session,
    lookup_agent_for_principal,
    lookup_session_for_principal,
)
from agent_host.domain import MessageStatus, SessionStatus, generate_prefixed_id

from .errors import (
    AgentAccessError,
    AgentNotFoundError,
    SessionAccessError,
    SessionNotFoundError,
)


class SessionService:
    """Create and fetch durable session records."""

    async def create_session(
        self,
        session: AsyncSession,
        agent_id: str,
        *,
        principal_id: str,
    ) -> SessionResponseBody:
        """Create a session pinned to the agent version active right now."""
        agent = await self.require_accessible_agent(
            session,
            agent_id,
            principal_id=principal_id,
        )
        if agent.active_version_id is None:
            raise RuntimeError(f"Agent {agent.id!r} does not have an active version.")

        created_at = datetime.now(tz=UTC)
        created = Session(
            id=generate_prefixed_id("sess"),
            organization_id=principal_id,
            agent_id=agent.id,
            version_id=agent.active_version_id,
            status=SessionStatus.IDLE.value,
            last_message_id=None,
            last_message_status=None,
            created_at=created_at,
        )
        session.add(created)
        await session.commit()

        return self._build_response(created)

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
            status=SessionStatus(record.status),
            last_message_id=record.last_message_id,
            last_message_status=last_message_status,
            created_at=created_at,
        )
