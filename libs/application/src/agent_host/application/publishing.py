"""Application services for agent publish flows."""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application.execution_backends import ExecutionBackendControlPlane
from agent_host.contracts import (
    AgentManifest,
    CreateAgentRequest,
    CreateAgentResponse,
    PublishAgentVersionRequest,
    PublishAgentVersionResponse,
)
from agent_host.db import (
    Agent,
    ExecutionBackend,
    SourceSnapshot,
    Version,
    get_version,
    lookup_agent_for_principal,
    lookup_source_snapshot_for_principal,
)
from agent_host.domain import SourceSnapshotStatus, generate_prefixed_id
from agent_host.execution.object_store import SourceSnapshotObjectStore
from agent_host.execution.runtime_images import (
    RuntimeImageBuildFailure as ExecutionRuntimeImageBuildFailure,
    RuntimeImageBuildPlatformError as ExecutionRuntimeImageBuildPlatformError,
    RuntimeImageBuildRequest,
    RuntimeImageBuildResult,
    RuntimeImageBuilder,
)

from .bundle_inspection import load_bundle_from_archive_bytes
from .errors import (
    AgentAccessError,
    AgentNotFoundError,
    ExecutionBackendAccessError,
    ExecutionBackendNotFoundError,
    ExecutionBackendValidationError,
    ManifestValidationError,
    RuntimeImageBuildError,
    RuntimeImageBuildPlatformError,
    SourceSnapshotAccessError,
    SourceSnapshotNotFoundError,
    SourceSnapshotNotReadyError,
)

logger = logging.getLogger(__name__)


class AgentPublishingService:
    """Create agents and publish immutable versions from ready snapshots."""

    def __init__(
        self,
        *,
        object_store: SourceSnapshotObjectStore | None = None,
        execution_backend_control_plane: ExecutionBackendControlPlane | None = None,
        runtime_image_builder: RuntimeImageBuilder | None = None,
    ) -> None:
        self._object_store = object_store
        self._execution_backend_control_plane = execution_backend_control_plane
        self._runtime_image_builder = runtime_image_builder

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
        execution_backend_id = await self._validate_execution_backend_selection(
            session,
            principal_id=principal_id,
            manifest=request.manifest,
            runtime_metadata=request.runtime_metadata,
            execution_backend_id=request.execution_backend_id,
        )
        agent_id = generate_prefixed_id("agt")
        version_id = generate_prefixed_id("ver")
        snapshot_id = snapshot.id
        snapshot_object_key = snapshot.object_key
        source_metadata = self._build_source_metadata(snapshot)
        manifest_json = request.manifest.to_dict()
        runtime_image_request = RuntimeImageBuildRequest(
            version_id=version_id,
            source_snapshot_id=snapshot.id,
            source_bucket=snapshot.bucket,
            source_object_key=snapshot.object_key,
            source_archive_sha256=snapshot.archive_sha256,
            dockerfile_path=request.manifest.runtime.dockerfile,
        )
        await session.rollback()
        runtime_image = await self._build_runtime_image(runtime_image_request)

        agent = Agent(
            id=agent_id,
            name=request.name,
            organization_id=principal_id,
        )
        version = Version(
            id=version_id,
            agent=agent,
            source_snapshot_id=snapshot_id,
            manifest_json=manifest_json,
            source_bundle_key=snapshot_object_key,
            source_metadata=source_metadata,
            runtime_metadata_json=request.runtime_metadata,
            runtime_image_ref=runtime_image.runtime_image_ref,
            runtime_image_digest=runtime_image.runtime_image_digest,
            execution_backend_id=execution_backend_id,
            created_by_api_key_id=api_key_id,
        )
        try:
            session.add_all([agent, version])
            await session.flush()
            agent.active_version_id = version.id
            await session.commit()
        except Exception:
            await session.rollback()
            logger.warning(
                "publish.runtime_image_orphaned",
                extra={
                    "version_id": version_id,
                    "runtime_image_ref": runtime_image.runtime_image_ref,
                },
            )
            raise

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
        runtime_metadata = (
            request.runtime_metadata
            if request.runtime_metadata is not None
            else prior_runtime_metadata
        )
        execution_backend_id = await self._validate_execution_backend_selection(
            session,
            principal_id=principal_id,
            manifest=request.manifest,
            runtime_metadata=runtime_metadata,
            execution_backend_id=request.execution_backend_id,
        )
        version_id = generate_prefixed_id("ver")
        agent_id = agent.id
        snapshot_id = snapshot.id
        snapshot_object_key = snapshot.object_key
        source_metadata = self._build_source_metadata(snapshot)
        manifest_json = request.manifest.to_dict()
        runtime_image_request = RuntimeImageBuildRequest(
            version_id=version_id,
            source_snapshot_id=snapshot.id,
            source_bucket=snapshot.bucket,
            source_object_key=snapshot.object_key,
            source_archive_sha256=snapshot.archive_sha256,
            dockerfile_path=request.manifest.runtime.dockerfile,
        )
        await session.rollback()
        runtime_image = await self._build_runtime_image(runtime_image_request)
        persisted_agent = await session.get(Agent, agent_id)
        if persisted_agent is None:
            raise RuntimeError(f"Agent {agent_id!r} disappeared before publish commit.")
        version = Version(
            id=version_id,
            agent=persisted_agent,
            source_snapshot_id=snapshot_id,
            manifest_json=manifest_json,
            source_bundle_key=snapshot_object_key,
            source_metadata=source_metadata,
            runtime_metadata_json=runtime_metadata,
            runtime_image_ref=runtime_image.runtime_image_ref,
            runtime_image_digest=runtime_image.runtime_image_digest,
            execution_backend_id=execution_backend_id,
            created_by_api_key_id=api_key_id,
        )
        try:
            session.add(version)
            await session.flush()
            persisted_agent.active_version_id = version.id
            await session.commit()
        except Exception:
            await session.rollback()
            logger.warning(
                "publish.runtime_image_orphaned",
                extra={
                    "version_id": version_id,
                    "runtime_image_ref": runtime_image.runtime_image_ref,
                },
            )
            raise

        return PublishAgentVersionResponse(
            agent_id=agent_id,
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

    async def _validate_execution_backend_selection(
        self,
        session: AsyncSession,
        *,
        principal_id: str,
        manifest: AgentManifest,
        runtime_metadata: dict[str, Any] | None,
        execution_backend_id: str | None,
    ) -> str | None:
        explicit_managed_execution_backend = _get_explicit_managed_execution_backend(
            runtime_metadata
        )
        if manifest.sdk != "pi":
            if execution_backend_id is not None:
                raise ExecutionBackendValidationError(
                    "execution_backend_id is only supported for sdk 'pi'."
                )
            return None

        if explicit_managed_execution_backend not in (None, "sandbox"):
            raise ExecutionBackendValidationError(
                "Managed Pi runtime currently requires runtime_metadata.agent_host.execution_backend to be omitted or 'sandbox'."
            )
        if execution_backend_id is None:
            raise ExecutionBackendValidationError(
                "execution_backend_id is required for sdk 'pi'."
            )

        backend = await self._require_publishable_execution_backend(
            session,
            execution_backend_id=execution_backend_id,
            principal_id=principal_id,
        )
        if self._execution_backend_control_plane is not None:
            self._execution_backend_control_plane.validate_publish_selection(
                provider=backend.provider
            )
        return backend.id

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

    async def _build_runtime_image(
        self,
        request: RuntimeImageBuildRequest,
    ) -> RuntimeImageBuildResult:
        if self._runtime_image_builder is None:
            raise RuntimeImageBuildPlatformError(
                "Runtime image builder is not configured."
            )
        try:
            return await self._runtime_image_builder.build_runtime_image(request)
        except ExecutionRuntimeImageBuildFailure as exc:
            raise RuntimeImageBuildError(str(exc)) from exc
        except ExecutionRuntimeImageBuildPlatformError as exc:
            raise RuntimeImageBuildPlatformError(str(exc)) from exc

    @staticmethod
    async def _require_publishable_execution_backend(
        session: AsyncSession,
        *,
        execution_backend_id: str,
        principal_id: str,
    ) -> ExecutionBackend:
        result = await session.execute(
            select(ExecutionBackend).where(ExecutionBackend.id == execution_backend_id)
        )
        backend = result.scalar_one_or_none()
        if backend is None:
            raise ExecutionBackendNotFoundError(
                f"Unknown execution backend {execution_backend_id!r}."
            )
        if backend.organization_id != principal_id:
            raise ExecutionBackendAccessError(
                f"Organization {principal_id!r} cannot access execution backend "
                f"{execution_backend_id!r}."
            )
        if backend.deleted_at is not None:
            raise ExecutionBackendNotFoundError(
                f"Unknown execution backend {execution_backend_id!r}."
            )
        if backend.status.value != "ready":
            raise ExecutionBackendValidationError(
                f"Execution backend {execution_backend_id!r} is not ready."
            )
        return backend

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


def _get_explicit_managed_execution_backend(
    runtime_metadata: dict[str, Any] | None,
) -> str | None:
    if runtime_metadata is None:
        return None
    raw_agent_host = runtime_metadata.get("agent_host")
    if raw_agent_host is None:
        return None
    if not isinstance(raw_agent_host, dict):
        raise ExecutionBackendValidationError(
            "runtime_metadata.agent_host must be an object."
        )
    raw_execution_backend = raw_agent_host.get("execution_backend")
    if raw_execution_backend is None:
        return None
    if not isinstance(raw_execution_backend, str):
        raise ExecutionBackendValidationError(
            "runtime_metadata.agent_host.execution_backend must be a string."
        )
    if raw_execution_backend not in {"sandbox", "worker"}:
        raise ExecutionBackendValidationError(
            "runtime_metadata.agent_host.execution_backend must be 'sandbox' or 'worker'."
        )
    return raw_execution_backend
