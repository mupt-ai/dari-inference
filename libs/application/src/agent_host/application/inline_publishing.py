"""Application service for inline source-bundle publishing flows."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import (
    CreateAgentRequest,
    CreateAgentResponse,
    CreateInlineAgentRequest,
    CreateSourceSnapshotRequest,
    InlineSourceBundle,
    PublishAgentVersionRequest,
    PublishAgentVersionResponse,
    PublishInlineAgentVersionRequest,
)
from agent_host.domain import (
    SourceSnapshotStatus,
)

from .errors import SourceSnapshotFinalizeError
from .publishing import AgentPublishingService
from .source_snapshots import SourceSnapshotService


class InlineAgentPublishingService:
    """Orchestrate snapshot ingestion and publishing for inline uploads."""

    def __init__(
        self,
        *,
        session: AsyncSession,
        source_snapshot_service: SourceSnapshotService,
        publishing_service: AgentPublishingService,
    ) -> None:
        self._session = session
        self._source_snapshot_service = source_snapshot_service
        self._publishing_service = publishing_service

    async def create_agent(
        self,
        request: CreateInlineAgentRequest,
        *,
        principal_id: str,
    ) -> CreateAgentResponse:
        """Create an agent after ingesting an inline source bundle."""
        source_snapshot_id = await self._create_ready_source_snapshot(
            request.source,
            principal_id=principal_id,
        )
        return await self._publishing_service.create_agent(
            self._session,
            CreateAgentRequest(
                name=request.name,
                source_snapshot_id=source_snapshot_id,
                manifest=request.manifest,
                runtime_metadata=request.runtime_metadata,
                execution_backend_id=request.execution_backend_id,
            ),
            principal_id=principal_id,
        )

    async def publish_agent_version(
        self,
        request: PublishInlineAgentVersionRequest,
        *,
        principal_id: str,
    ) -> PublishAgentVersionResponse:
        """Publish a new version after ingesting an inline source bundle."""
        await self._publishing_service.ensure_can_publish_agent(
            self._session,
            request.agent_id,
            principal_id=principal_id,
        )
        source_snapshot_id = await self._create_ready_source_snapshot(
            request.source,
            principal_id=principal_id,
        )
        return await self._publishing_service.publish_agent_version(
            self._session,
            PublishAgentVersionRequest(
                agent_id=request.agent_id,
                source_snapshot_id=source_snapshot_id,
                manifest=request.manifest,
                runtime_metadata=request.runtime_metadata,
                execution_backend_id=request.execution_backend_id,
            ),
            principal_id=principal_id,
        )

    async def _create_ready_source_snapshot(
        self,
        source: InlineSourceBundle,
        *,
        principal_id: str,
    ) -> str:
        finalized = await self._source_snapshot_service.ingest_source_snapshot(
            self._session,
            CreateSourceSnapshotRequest(
                archive_sha256=source.archive_sha256.lower(),
                size_bytes=source.size_bytes,
                origin=source.origin,
                audit_metadata=source.audit_metadata,
                metadata=source.metadata,
            ),
            archive_bytes=source.archive_bytes,
            principal_id=principal_id,
        )
        if finalized.status is not SourceSnapshotStatus.READY:
            detail = finalized.failure_reason or (
                "Source snapshot failed verification after upload."
            )
            raise SourceSnapshotFinalizeError(detail)
        return finalized.source_snapshot_id
