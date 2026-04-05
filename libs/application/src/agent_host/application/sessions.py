"""Application services for session resources."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import SessionResponse
from agent_host.db import Agent, Session, SessionExecution
from agent_host.domain import MessageStatus, generate_prefixed_id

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
    ) -> SessionResponse:
        """Create a session pinned to the agent version active right now."""
        agent = await self._require_accessible_agent(
            session,
            agent_id,
            principal_id=principal_id,
        )
        if agent.active_version_id is None:
            raise RuntimeError(f"Agent {agent.id!r} does not have an active version.")

        created_at = datetime.now(tz=UTC)
        created = Session(
            id=generate_prefixed_id("sess"),
            agent_id=agent.id,
            version_id=agent.active_version_id,
            last_message_id=None,
            last_message_status=None,
            created_at=created_at,
        )
        execution = SessionExecution(
            session_id=created.id,
            state="idle",
            created_at=created_at,
            updated_at=created_at,
        )
        session.add(created)
        session.add(execution)
        await session.commit()

        return self._build_response(created)

    async def get_session(
        self,
        session: AsyncSession,
        session_id: str,
        *,
        principal_id: str,
    ) -> SessionResponse:
        """Return the canonical session record visible to the caller."""
        record = await self._require_accessible_session(
            session,
            session_id,
            principal_id=principal_id,
        )
        return self._build_response(record)

    @staticmethod
    async def _require_accessible_agent(
        session: AsyncSession,
        agent_id: str,
        *,
        principal_id: str,
    ) -> Agent:
        agent = await session.get(Agent, agent_id)
        if agent is None:
            raise AgentNotFoundError(f"Unknown agent {agent_id!r}.")
        if agent.owner_principal_id != principal_id:
            raise AgentAccessError(
                f"Principal {principal_id!r} cannot access agent {agent_id!r}."
            )
        return agent

    async def _require_accessible_session(
        self,
        session: AsyncSession,
        session_id: str,
        *,
        principal_id: str,
    ) -> Session:
        record = await session.get(Session, session_id)
        if record is None:
            raise SessionNotFoundError(f"Unknown session {session_id!r}.")

        try:
            await self._require_accessible_agent(
                session,
                record.agent_id,
                principal_id=principal_id,
            )
        except AgentAccessError as exc:
            raise SessionAccessError(
                f"Principal {principal_id!r} cannot access session {session_id!r}."
            ) from exc
        return record

    @staticmethod
    def _build_response(record: Session) -> SessionResponse:
        created_at = record.created_at
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=UTC)

        last_message_status = None
        if record.last_message_status is not None:
            last_message_status = MessageStatus(record.last_message_status)

        return SessionResponse(
            id=record.id,
            agent_id=record.agent_id,
            version_id=record.version_id,
            last_message_id=record.last_message_id,
            last_message_status=last_message_status,
            created_at=created_at,
        )
