"""Application services for session resources."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import SessionResponse
from agent_host.db import Agent, Session
from agent_host.domain import generate_prefixed_id

from .errors import AgentAccessError, AgentNotFoundError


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
        session.add(created)
        await session.commit()

        return SessionResponse(
            id=created.id,
            agent_id=created.agent_id,
            version_id=created.version_id,
            last_message_id=created.last_message_id,
            last_message_status=created.last_message_status,
            created_at=created.created_at,
        )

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
