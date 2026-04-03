"""Application services for agent publish flows."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import (
    CreateAgentRequest,
    CreateAgentResponse,
    PublishAgentVersionRequest,
    PublishAgentVersionResponse,
)
from agent_host.db import Agent, AgentVersion, SourceSnapshot
from agent_host.domain import SourceSnapshotStatus, generate_prefixed_id

from .errors import (
    AgentAccessError,
    AgentNotFoundError,
    SourceSnapshotAccessError,
    SourceSnapshotNotFoundError,
    SourceSnapshotNotReadyError,
)


class AgentPublishingService:
    """Create agents and publish immutable versions from ready snapshots."""

    def __init__(self, *, api_base_url: str = "https://api.dari.dev/v1") -> None:
        self._api_base_url = api_base_url.rstrip("/")

    async def create_agent(
        self,
        session: AsyncSession,
        request: CreateAgentRequest,
        *,
        principal_id: str,
    ) -> CreateAgentResponse:
        """Create an agent and its initial active version."""
        snapshot = await self._require_ready_snapshot(
            session, request.source_snapshot_id, principal_id=principal_id
        )

        agent = Agent(
            id=generate_prefixed_id("agt"),
            name=request.name,
            owner_principal_id=principal_id,
        )
        version = AgentVersion(
            id=generate_prefixed_id("ver"),
            agent=agent,
            source_snapshot=snapshot,
            manifest_json=request.manifest,
            runtime_metadata_json=request.runtime_metadata,
            created_by_principal_id=principal_id,
        )
        session.add_all([agent, version])
        await session.flush()
        agent.active_version_id = version.id
        await session.commit()

        return CreateAgentResponse(
            agent_id=agent.id,
            version_id=version.id,
            agent_url=self._build_agent_url(agent.id),
            active_version_id=version.id,
        )

    async def publish_agent_version(
        self,
        session: AsyncSession,
        request: PublishAgentVersionRequest,
        *,
        principal_id: str,
    ) -> PublishAgentVersionResponse:
        """Publish a new version for an existing agent."""
        agent = await session.get(Agent, request.agent_id)
        if agent is None:
            raise AgentNotFoundError(f"Unknown agent {request.agent_id!r}.")
        if agent.owner_principal_id != principal_id:
            raise AgentAccessError(
                f"Principal {principal_id!r} cannot publish to agent "
                f"{request.agent_id!r}."
            )

        snapshot = await self._require_ready_snapshot(
            session, request.source_snapshot_id, principal_id=principal_id
        )
        prior_manifest, prior_runtime_metadata = await self._get_active_version_data(
            session, agent
        )
        version = AgentVersion(
            id=generate_prefixed_id("ver"),
            agent=agent,
            source_snapshot=snapshot,
            manifest_json=request.manifest or prior_manifest,
            runtime_metadata_json=(
                request.runtime_metadata
                if request.runtime_metadata is not None
                else prior_runtime_metadata
            ),
            created_by_principal_id=principal_id,
        )
        session.add(version)
        await session.flush()
        agent.active_version_id = version.id
        await session.commit()

        return PublishAgentVersionResponse(
            agent_id=agent.id,
            version_id=version.id,
            agent_url=self._build_agent_url(agent.id),
        )

    async def _require_ready_snapshot(
        self,
        session: AsyncSession,
        source_snapshot_id: str,
        *,
        principal_id: str,
    ) -> SourceSnapshot:
        snapshot = await session.get(SourceSnapshot, source_snapshot_id)
        if snapshot is None:
            raise SourceSnapshotNotFoundError(
                f"Unknown source snapshot {source_snapshot_id!r}."
            )
        if snapshot.created_by_principal_id != principal_id:
            raise SourceSnapshotAccessError(
                f"Principal {principal_id!r} cannot access snapshot "
                f"{source_snapshot_id!r}."
            )
        if snapshot.status is not SourceSnapshotStatus.READY:
            raise SourceSnapshotNotReadyError(
                f"Snapshot {source_snapshot_id!r} is not ready for publish."
            )
        return snapshot

    async def _get_active_version_data(
        self, session: AsyncSession, agent: Agent
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        if agent.active_version_id is None:
            raise RuntimeError(
                f"Agent {agent.id!r} does not have an active version."
            )

        statement = select(AgentVersion).where(
            AgentVersion.id == agent.active_version_id
        )
        result = await session.execute(statement)
        version = result.scalar_one()
        return version.manifest_json, version.runtime_metadata_json

    def _build_agent_url(self, agent_id: str) -> str:
        return f"{self._api_base_url}/agents/{agent_id}"
