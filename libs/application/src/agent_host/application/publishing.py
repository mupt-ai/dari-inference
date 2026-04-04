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
from agent_host.db import Agent, SourceSnapshot, Version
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
        version = Version(
            id=generate_prefixed_id("ver"),
            agent=agent,
            source_snapshot=snapshot,
            manifest_json=request.manifest,
            source_bundle_key=snapshot.object_key,
            source_metadata=self._build_source_metadata(snapshot),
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
        agent = await self._require_publishable_agent(
            session,
            request.agent_id,
            principal_id=principal_id,
        )

        snapshot = await self._require_ready_snapshot(
            session, request.source_snapshot_id, principal_id=principal_id
        )
        prior_manifest, prior_runtime_metadata = await self._get_active_version_data(
            session, agent
        )
        version = Version(
            id=generate_prefixed_id("ver"),
            agent=agent,
            source_snapshot=snapshot,
            manifest_json=request.manifest or prior_manifest,
            source_bundle_key=snapshot.object_key,
            source_metadata=self._build_source_metadata(snapshot),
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

    async def ensure_can_publish_agent(
        self,
        session: AsyncSession,
        agent_id: str,
        *,
        principal_id: str,
    ) -> None:
        """Validate that an agent exists and is publishable by the caller."""
        await self._require_publishable_agent(
            session,
            agent_id,
            principal_id=principal_id,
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

        statement = select(Version).where(Version.id == agent.active_version_id)
        result = await session.execute(statement)
        version = result.scalar_one()
        return version.manifest_json, version.runtime_metadata_json

    @staticmethod
    async def _require_publishable_agent(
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
                f"Principal {principal_id!r} cannot publish to agent "
                f"{agent_id!r}."
            )
        return agent

    @staticmethod
    def _build_source_metadata(snapshot: SourceSnapshot) -> dict[str, Any]:
        return {
            "source_snapshot_id": snapshot.id,
            "storage_provider": snapshot.storage_provider.value,
            "bucket": snapshot.bucket,
            "object_key": snapshot.object_key,
            "archive_format": snapshot.archive_format.value,
            "archive_sha256": snapshot.archive_sha256,
            "size_bytes": snapshot.size_bytes,
            "origin": snapshot.origin.value,
            "git_commit_sha": snapshot.git_commit_sha,
            "git_ref": snapshot.git_ref,
            "git_dirty": snapshot.git_dirty,
            "ci_provider": snapshot.ci_provider,
            "ci_run_id": snapshot.ci_run_id,
            "ci_run_url": snapshot.ci_run_url,
            "metadata": snapshot.metadata_json,
        }

    def _build_agent_url(self, agent_id: str) -> str:
        return f"{self._api_base_url}/agents/{agent_id}"
