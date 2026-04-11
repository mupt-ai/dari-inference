"""Application services for agent publish flows."""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import (
    AgentManifest,
    CreateAgentRequest,
    CreateAgentResponse,
    PublishAgentVersionRequest,
    PublishAgentVersionResponse,
)
from agent_host.db import (
    Agent,
    SourceSnapshot,
    Version,
    get_version,
    lookup_agent_for_principal,
    lookup_source_snapshot_for_principal,
)
from agent_host.domain import SourceSnapshotStatus, generate_prefixed_id
from agent_host.execution import SourceSnapshotObjectStore

from .bundle_inspection import load_bundle_from_archive_bytes
from .errors import (
    AgentAccessError,
    AgentNotFoundError,
    ManifestValidationError,
    SourceSnapshotAccessError,
    SourceSnapshotNotFoundError,
    SourceSnapshotNotReadyError,
)


class AgentPublishingService:
    """Create agents and publish immutable versions from ready snapshots."""

    def __init__(
        self,
        *,
        object_store: SourceSnapshotObjectStore | None = None,
    ) -> None:
        self._object_store = object_store

    async def create_agent(
        self,
        session: AsyncSession,
        request: CreateAgentRequest,
        *,
        principal_id: str,
        api_key_id: str | None = None,
    ) -> CreateAgentResponse:
        """Create an agent and its initial active version."""
        snapshot = await self._require_ready_snapshot(
            session, request.source_snapshot_id, principal_id=principal_id
        )
        await self._validate_manifest_against_snapshot(snapshot, request.manifest)

        agent = Agent(
            id=generate_prefixed_id("agt"),
            name=request.name,
            organization_id=principal_id,
        )
        version = Version(
            id=generate_prefixed_id("ver"),
            agent=agent,
            source_snapshot=snapshot,
            manifest_json=request.manifest.to_dict(),
            source_bundle_key=snapshot.object_key,
            source_metadata=self._build_source_metadata(snapshot),
            runtime_metadata_json=request.runtime_metadata,
            created_by_api_key_id=api_key_id,
        )
        session.add_all([agent, version])
        await session.flush()
        agent.active_version_id = version.id
        await session.commit()

        return CreateAgentResponse(
            agent_id=agent.id,
            version_id=version.id,
            active_version_id=version.id,
        )

    async def publish_agent_version(
        self,
        session: AsyncSession,
        request: PublishAgentVersionRequest,
        *,
        principal_id: str,
        api_key_id: str | None = None,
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
        await self._validate_manifest_against_snapshot(snapshot, request.manifest)
        _, prior_runtime_metadata = await self._get_active_version_data(session, agent)
        version = Version(
            id=generate_prefixed_id("ver"),
            agent=agent,
            source_snapshot=snapshot,
            manifest_json=request.manifest.to_dict(),
            source_bundle_key=snapshot.object_key,
            source_metadata=self._build_source_metadata(snapshot),
            runtime_metadata_json=(
                request.runtime_metadata
                if request.runtime_metadata is not None
                else prior_runtime_metadata
            ),
            created_by_api_key_id=api_key_id,
        )
        session.add(version)
        await session.flush()
        agent.active_version_id = version.id
        await session.commit()

        return PublishAgentVersionResponse(
            agent_id=agent.id,
            version_id=version.id,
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
        lookup = await lookup_source_snapshot_for_principal(
            session,
            source_snapshot_id=source_snapshot_id,
            principal_id=principal_id,
        )
        if lookup.record is None and not lookup.exists:
            raise SourceSnapshotNotFoundError(
                f"Unknown source snapshot {source_snapshot_id!r}."
            )
        if lookup.record is None:
            raise SourceSnapshotAccessError(
                f"Organization {principal_id!r} cannot access snapshot "
                f"{source_snapshot_id!r}."
            )
        snapshot = lookup.record
        if snapshot.status is not SourceSnapshotStatus.READY:
            raise SourceSnapshotNotReadyError(
                f"Snapshot {source_snapshot_id!r} is not ready for publish."
            )
        return snapshot

    async def _get_active_version_data(
        self, session: AsyncSession, agent: Agent
    ) -> tuple[AgentManifest, dict[str, Any] | None]:
        if agent.active_version_id is None:
            raise RuntimeError(f"Agent {agent.id!r} does not have an active version.")

        version = await get_version(session, version_id=agent.active_version_id)
        if version is None:
            raise RuntimeError(
                f"Active version {agent.active_version_id!r} for agent "
                f"{agent.id!r} was not found."
            )
        return (
            AgentManifest.from_stored_object(version.manifest_json),
            version.runtime_metadata_json,
        )

    async def _validate_manifest_against_snapshot(
        self,
        snapshot: SourceSnapshot,
        manifest: AgentManifest,
    ) -> None:
        if self._object_store is None:
            raise RuntimeError("Source snapshot object store is not configured.")

        archive_bytes = bytearray()
        async for chunk in self._object_store.read_object_chunks(
            bucket=snapshot.bucket,
            object_key=snapshot.object_key,
        ):
            archive_bytes.extend(chunk)

        archive_manifest = load_bundle_from_archive_bytes(bytes(archive_bytes))
        request_payload = manifest.to_dict()
        archive_payload = archive_manifest.to_dict()
        if archive_payload != request_payload:
            raise ManifestValidationError(
                "Uploaded source snapshot bundle did not match the publish request manifest."
            )

    @staticmethod
    async def _require_publishable_agent(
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
            f"Organization {principal_id!r} cannot publish to agent {agent_id!r}."
        )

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
