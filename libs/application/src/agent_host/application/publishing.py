"""Application services for agent publish flows."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import logging
from typing import Any, Protocol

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
    PreparedRuntimeRef,
    SourceSnapshot,
    Version,
    get_version,
    lookup_agent_for_principal,
    lookup_source_snapshot_for_principal,
)
from agent_host.domain import SourceSnapshotStatus, generate_prefixed_id
from agent_host.execution.runtime.images import (
    RuntimeImageBuildFailure as ExecutionRuntimeImageBuildFailure,
    RuntimeImageBuildPlatformError as ExecutionRuntimeImageBuildPlatformError,
    RuntimeImageBuildRequest,
    RuntimeImageBuildResult,
    RuntimeImageBuilder,
    RuntimeImageCleanupRequest,
)
from agent_host.execution.runtime.prepared import (
    PreparedRuntimeBuildFailure as ExecutionPreparedRuntimeBuildFailure,
    PreparedRuntimeBuildPlatformError as ExecutionPreparedRuntimeBuildPlatformError,
    PreparedRuntimeBuildRequest,
    PreparedRuntimeBuildResult,
    PreparedRuntimeBuilder,
    PreparedRuntimeCleanupRequest,
    clear_manifest_sandbox_prepared_runtime_metadata,
    merge_manifest_sandbox_prepared_runtime_metadata,
)
from agent_host.execution.storage.object_store import (
    SourceSnapshotObjectStore,
)

from .bundle_inspection import LoadedBundle, load_bundle_details_from_archive_bytes
from .errors import (
    AgentAccessError,
    AgentNotFoundError,
    ExecutionBackendPlatformError,
    ExecutionBackendAccessError,
    ExecutionBackendNotFoundError,
    ExecutionBackendValidationError,
    ManifestValidationError,
    OrganizationCredentialNotFoundError,
    PreparedRuntimeBuildError,
    PreparedRuntimeBuildPlatformError,
    RuntimeImageBuildError,
    RuntimeImageBuildPlatformError,
    SourceSnapshotAccessError,
    SourceSnapshotNotFoundError,
    SourceSnapshotNotReadyError,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _ValidatedSnapshotBundle:
    bundle: LoadedBundle
    archive_bytes: bytes


class _OrganizationCredentialResolver(Protocol):
    async def resolve_one(
        self,
        organization_id: str,
        name: str,
        *,
        touch_last_used: bool = True,
    ) -> Any: ...


class AgentPublishingService:
    """Create agents and publish immutable versions from ready snapshots."""

    def __init__(
        self,
        *,
        object_store: SourceSnapshotObjectStore | None = None,
        execution_backend_control_plane: ExecutionBackendControlPlane | None = None,
        organization_credential_resolver: _OrganizationCredentialResolver | None = None,
        runtime_image_builder: RuntimeImageBuilder | None = None,
        prepared_runtime_builder: PreparedRuntimeBuilder | None = None,
    ) -> None:
        self._object_store = object_store
        self._execution_backend_control_plane = execution_backend_control_plane
        self._organization_credential_resolver = organization_credential_resolver
        self._runtime_image_builder = runtime_image_builder
        self._prepared_runtime_builder = prepared_runtime_builder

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
        validated_bundle = await self._validate_manifest_against_snapshot(
            snapshot, request.manifest
        )
        bundle = validated_bundle.bundle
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
        snapshot_bucket = snapshot.bucket
        snapshot_object_key = snapshot.object_key
        snapshot_archive_sha256 = snapshot.archive_sha256
        source_metadata = self._build_source_metadata(snapshot)
        manifest_json = request.manifest.to_dict()
        await session.rollback()
        runtime_image: RuntimeImageBuildResult | None = None
        prepared_runtime: PreparedRuntimeBuildResult | None = None
        try:
            if request.manifest.sandbox is not None:
                provider_api_key = await self._resolve_manifest_sandbox_api_key(
                    principal_id=principal_id,
                    manifest=request.manifest,
                    touch_last_used=True,
                )
                prepared_runtime = await self._build_prepared_runtime(
                    PreparedRuntimeBuildRequest(
                        version_id=version_id,
                        source_archive_bytes=validated_bundle.archive_bytes,
                        dockerfile_path=request.manifest.runtime.dockerfile,
                        provider=request.manifest.sandbox.provider,
                        provider_api_key=provider_api_key,
                    )
                )
            else:
                runtime_image = await self._build_runtime_image(
                    RuntimeImageBuildRequest(
                        version_id=version_id,
                        source_snapshot_id=snapshot_id,
                        source_bucket=snapshot_bucket,
                        source_object_key=snapshot_object_key,
                        source_archive_sha256=snapshot_archive_sha256,
                        dockerfile_path=request.manifest.runtime.dockerfile,
                    )
                )
                prepared_runtime = await self._maybe_build_prepared_runtime(
                    runtime_image=runtime_image,
                    version_id=version_id,
                    execution_backend_id=execution_backend_id,
                )
            runtime_metadata = _finalize_runtime_metadata(
                request.runtime_metadata,
                manifest=request.manifest,
                system_prompt=bundle.system_prompt,
                prepared_runtime=prepared_runtime,
            )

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
                runtime_metadata_json=runtime_metadata,
                runtime_image_ref=(
                    None if runtime_image is None else runtime_image.runtime_image_ref
                ),
                runtime_image_digest=(
                    None
                    if runtime_image is None
                    else runtime_image.runtime_image_digest
                ),
                execution_backend_id=execution_backend_id,
                created_by_api_key_id=api_key_id,
            )
            prepared_runtime_record = self._build_prepared_runtime_record(
                version_id=version_id,
                execution_backend_id=execution_backend_id,
                runtime_image_ref=(
                    None if runtime_image is None else runtime_image.runtime_image_ref
                ),
                prepared_runtime=prepared_runtime,
            )
            session.add_all([agent, version])
            if prepared_runtime_record is not None:
                session.add(prepared_runtime_record)
            await session.flush()
            agent.active_version_id = version.id
            await session.commit()
        except Exception:
            await session.rollback()
            await self._cleanup_failed_prepared_runtime(
                principal_id=principal_id,
                version_id=version_id,
                execution_backend_id=execution_backend_id,
                manifest=request.manifest,
                prepared_runtime=prepared_runtime,
            )
            await self._cleanup_failed_runtime_image(
                version_id=version_id,
                runtime_image_ref=(
                    None if runtime_image is None else runtime_image.runtime_image_ref
                ),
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
        validated_bundle = await self._validate_manifest_against_snapshot(
            snapshot, request.manifest
        )
        bundle = validated_bundle.bundle
        _, prior_runtime_metadata = await self._get_active_version_data(session, agent)
        requested_runtime_metadata = (
            request.runtime_metadata
            if request.runtime_metadata is not None
            else prior_runtime_metadata
        )
        execution_backend_id = await self._validate_execution_backend_selection(
            session,
            principal_id=principal_id,
            manifest=request.manifest,
            runtime_metadata=requested_runtime_metadata,
            execution_backend_id=request.execution_backend_id,
        )
        version_id = generate_prefixed_id("ver")
        agent_id = agent.id
        snapshot_id = snapshot.id
        snapshot_bucket = snapshot.bucket
        snapshot_object_key = snapshot.object_key
        snapshot_archive_sha256 = snapshot.archive_sha256
        source_metadata = self._build_source_metadata(snapshot)
        manifest_json = request.manifest.to_dict()
        await session.rollback()
        runtime_image: RuntimeImageBuildResult | None = None
        prepared_runtime: PreparedRuntimeBuildResult | None = None
        try:
            if request.manifest.sandbox is not None:
                provider_api_key = await self._resolve_manifest_sandbox_api_key(
                    principal_id=principal_id,
                    manifest=request.manifest,
                    touch_last_used=True,
                )
                prepared_runtime = await self._build_prepared_runtime(
                    PreparedRuntimeBuildRequest(
                        version_id=version_id,
                        source_archive_bytes=validated_bundle.archive_bytes,
                        dockerfile_path=request.manifest.runtime.dockerfile,
                        provider=request.manifest.sandbox.provider,
                        provider_api_key=provider_api_key,
                    )
                )
            else:
                runtime_image = await self._build_runtime_image(
                    RuntimeImageBuildRequest(
                        version_id=version_id,
                        source_snapshot_id=snapshot_id,
                        source_bucket=snapshot_bucket,
                        source_object_key=snapshot_object_key,
                        source_archive_sha256=snapshot_archive_sha256,
                        dockerfile_path=request.manifest.runtime.dockerfile,
                    )
                )
                prepared_runtime = await self._maybe_build_prepared_runtime(
                    runtime_image=runtime_image,
                    version_id=version_id,
                    execution_backend_id=execution_backend_id,
                )
            runtime_metadata = _finalize_runtime_metadata(
                requested_runtime_metadata,
                manifest=request.manifest,
                system_prompt=bundle.system_prompt,
                prepared_runtime=prepared_runtime,
            )
            persisted_agent = await session.get(Agent, agent_id)
            if persisted_agent is None:
                raise RuntimeError(
                    f"Agent {agent_id!r} disappeared before publish commit."
                )
            version = Version(
                id=version_id,
                agent=persisted_agent,
                source_snapshot_id=snapshot_id,
                manifest_json=manifest_json,
                source_bundle_key=snapshot_object_key,
                source_metadata=source_metadata,
                runtime_metadata_json=runtime_metadata,
                runtime_image_ref=(
                    None if runtime_image is None else runtime_image.runtime_image_ref
                ),
                runtime_image_digest=(
                    None
                    if runtime_image is None
                    else runtime_image.runtime_image_digest
                ),
                execution_backend_id=execution_backend_id,
                created_by_api_key_id=api_key_id,
            )
            prepared_runtime_record = self._build_prepared_runtime_record(
                version_id=version_id,
                execution_backend_id=execution_backend_id,
                runtime_image_ref=(
                    None if runtime_image is None else runtime_image.runtime_image_ref
                ),
                prepared_runtime=prepared_runtime,
            )
            session.add(version)
            if prepared_runtime_record is not None:
                session.add(prepared_runtime_record)
            await session.flush()
            persisted_agent.active_version_id = version.id
            await session.commit()
        except Exception:
            await session.rollback()
            await self._cleanup_failed_prepared_runtime(
                principal_id=principal_id,
                version_id=version_id,
                execution_backend_id=execution_backend_id,
                manifest=request.manifest,
                prepared_runtime=prepared_runtime,
            )
            await self._cleanup_failed_runtime_image(
                version_id=version_id,
                runtime_image_ref=(
                    None if runtime_image is None else runtime_image.runtime_image_ref
                ),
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
            raise ExecutionBackendValidationError("Only sdk 'pi' is supported.")

        if explicit_managed_execution_backend not in (None, "sandbox"):
            raise ExecutionBackendValidationError(
                "Managed Pi runtime currently requires runtime_metadata.agent_host.execution_backend to be omitted or 'sandbox'."
            )
        if manifest.sandbox is not None:
            if execution_backend_id is not None:
                raise ExecutionBackendValidationError(
                    "execution_backend_id must be omitted when manifest.sandbox is configured."
                )
            if self._execution_backend_control_plane is not None:
                self._execution_backend_control_plane.validate_publish_selection(
                    provider=manifest.sandbox.provider
                )
            await self._validate_manifest_sandbox_credential(
                principal_id=principal_id,
                manifest=manifest,
            )
            return None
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
    ) -> _ValidatedSnapshotBundle:
        if self._object_store is None:
            raise RuntimeError("Source snapshot object store is not configured.")

        archive_bytes = bytearray()
        async for chunk in self._object_store.read_object_chunks(
            bucket=snapshot.bucket,
            object_key=snapshot.object_key,
        ):
            archive_bytes.extend(chunk)

        archive_bytes_value = bytes(archive_bytes)
        bundle = load_bundle_details_from_archive_bytes(archive_bytes_value)
        request_payload = manifest.to_dict()
        archive_payload = bundle.manifest.to_dict()
        if archive_payload != request_payload:
            raise ManifestValidationError(
                "Uploaded source snapshot bundle did not match the publish request manifest."
            )
        return _ValidatedSnapshotBundle(
            bundle=bundle,
            archive_bytes=archive_bytes_value,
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

    async def _maybe_build_prepared_runtime(
        self,
        *,
        runtime_image: RuntimeImageBuildResult,
        version_id: str,
        execution_backend_id: str | None,
    ) -> PreparedRuntimeBuildResult | None:
        if execution_backend_id is None:
            return None
        return await self._build_prepared_runtime(
            PreparedRuntimeBuildRequest(
                version_id=version_id,
                runtime_image_ref=runtime_image.runtime_image_ref,
                execution_backend_id=execution_backend_id,
            )
        )

    async def _build_prepared_runtime(
        self,
        request: PreparedRuntimeBuildRequest,
    ) -> PreparedRuntimeBuildResult:
        if self._prepared_runtime_builder is None:
            raise PreparedRuntimeBuildPlatformError(
                "Prepared runtime builder is not configured."
            )
        try:
            return await self._prepared_runtime_builder.build_prepared_runtime(request)
        except ExecutionPreparedRuntimeBuildFailure as exc:
            raise PreparedRuntimeBuildError(str(exc)) from exc
        except ExecutionPreparedRuntimeBuildPlatformError as exc:
            raise PreparedRuntimeBuildPlatformError(str(exc)) from exc

    async def _delete_prepared_runtime(
        self,
        *,
        principal_id: str,
        execution_backend_id: str | None,
        manifest: AgentManifest,
        prepared_runtime: PreparedRuntimeBuildResult,
    ) -> None:
        if self._prepared_runtime_builder is None:
            return
        provider_api_key = (
            None
            if manifest.sandbox is None
            else await self._resolve_manifest_sandbox_api_key(
                principal_id=principal_id,
                manifest=manifest,
                touch_last_used=False,
            )
        )
        await self._prepared_runtime_builder.delete_prepared_runtime(
            PreparedRuntimeCleanupRequest(
                execution_backend_id=execution_backend_id,
                provider=prepared_runtime.provider,
                prepared_ref=prepared_runtime.prepared_ref,
                provider_api_key=provider_api_key,
                metadata_json=prepared_runtime.metadata_json,
            )
        )

    async def _delete_runtime_image(
        self,
        *,
        runtime_image_ref: str,
    ) -> None:
        if self._runtime_image_builder is None:
            return
        await self._runtime_image_builder.delete_runtime_image(
            RuntimeImageCleanupRequest(runtime_image_ref=runtime_image_ref)
        )

    async def _cleanup_failed_prepared_runtime(
        self,
        *,
        principal_id: str,
        version_id: str,
        execution_backend_id: str | None,
        manifest: AgentManifest,
        prepared_runtime: PreparedRuntimeBuildResult | None,
    ) -> None:
        if prepared_runtime is None:
            return
        try:
            await self._delete_prepared_runtime(
                principal_id=principal_id,
                execution_backend_id=execution_backend_id,
                manifest=manifest,
                prepared_runtime=prepared_runtime,
            )
        except Exception:
            logger.warning(
                "publish.prepared_runtime_cleanup_failed",
                extra={
                    "version_id": version_id,
                    "execution_backend_id": execution_backend_id,
                    "prepared_ref": prepared_runtime.prepared_ref,
                },
                exc_info=True,
            )

    async def _validate_manifest_sandbox_credential(
        self,
        *,
        principal_id: str,
        manifest: AgentManifest,
    ) -> None:
        if manifest.sandbox is None:
            return
        if self._organization_credential_resolver is None:
            raise ExecutionBackendPlatformError(
                "Organization credential resolver is not configured."
            )
        try:
            await self._organization_credential_resolver.resolve_one(
                principal_id,
                manifest.sandbox.provider_api_key_secret,
                touch_last_used=False,
            )
        except (OrganizationCredentialNotFoundError, ValueError) as exc:
            raise ExecutionBackendValidationError(str(exc)) from exc
        except Exception as exc:
            raise ExecutionBackendPlatformError(
                "Failed to resolve the referenced sandbox provider credential."
            ) from exc

    async def _resolve_manifest_sandbox_api_key(
        self,
        *,
        principal_id: str,
        manifest: AgentManifest,
        touch_last_used: bool,
    ) -> str:
        if manifest.sandbox is None:
            raise PreparedRuntimeBuildPlatformError(
                "Manifest sandbox configuration is required to resolve the provider API key."
            )
        if self._organization_credential_resolver is None:
            raise PreparedRuntimeBuildPlatformError(
                "Organization credential resolver is not configured."
            )
        try:
            credential = await self._organization_credential_resolver.resolve_one(
                principal_id,
                manifest.sandbox.provider_api_key_secret,
                touch_last_used=touch_last_used,
            )
        except (OrganizationCredentialNotFoundError, ValueError) as exc:
            raise PreparedRuntimeBuildError(str(exc)) from exc
        except Exception as exc:
            raise PreparedRuntimeBuildPlatformError(
                "Failed to resolve the referenced sandbox provider credential."
            ) from exc
        value = getattr(credential, "value", None)
        if not isinstance(value, str) or not value.strip():
            raise PreparedRuntimeBuildPlatformError(
                "Resolved sandbox provider credential did not contain a usable value."
            )
        return value

    async def _cleanup_failed_runtime_image(
        self,
        *,
        version_id: str,
        runtime_image_ref: str | None,
    ) -> None:
        if runtime_image_ref is None:
            return
        try:
            await self._delete_runtime_image(runtime_image_ref=runtime_image_ref)
        except Exception:
            logger.warning(
                "publish.runtime_image_cleanup_failed",
                extra={
                    "version_id": version_id,
                    "runtime_image_ref": runtime_image_ref,
                },
                exc_info=True,
            )
            logger.warning(
                "publish.runtime_image_orphaned",
                extra={
                    "version_id": version_id,
                    "runtime_image_ref": runtime_image_ref,
                },
            )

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

    @staticmethod
    def _build_prepared_runtime_record(
        *,
        version_id: str,
        execution_backend_id: str | None,
        runtime_image_ref: str | None,
        prepared_runtime: PreparedRuntimeBuildResult | None,
    ) -> PreparedRuntimeRef | None:
        if execution_backend_id is None or prepared_runtime is None:
            return None
        if runtime_image_ref is None:
            raise RuntimeError(
                "Prepared runtime records require runtime_image_ref for managed backends."
            )
        return PreparedRuntimeRef(
            id=generate_prefixed_id("prr"),
            version_id=version_id,
            execution_backend_id=execution_backend_id,
            provider=prepared_runtime.provider,
            runtime_image_ref=runtime_image_ref,
            prepared_ref=prepared_runtime.prepared_ref,
            metadata_json=prepared_runtime.metadata_json,
        )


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


def _merge_manifest_system_prompt(
    runtime_metadata: dict[str, Any] | None,
    *,
    system_prompt: str,
) -> dict[str, Any]:
    merged = {} if runtime_metadata is None else deepcopy(runtime_metadata)
    agent_host = merged.setdefault("agent_host", {})
    if not isinstance(agent_host, dict):
        raise ManifestValidationError(
            "runtime_metadata.agent_host must be an object when provided."
        )
    raw_managed_resources = agent_host.get("managed_resources")
    if isinstance(raw_managed_resources, dict):
        managed_resources = raw_managed_resources
    else:
        managed_resources = {}
        agent_host["managed_resources"] = managed_resources
    managed_resources["system_prompt"] = system_prompt
    return merged


def _finalize_runtime_metadata(
    runtime_metadata: dict[str, Any] | None,
    *,
    manifest: AgentManifest,
    system_prompt: str,
    prepared_runtime: PreparedRuntimeBuildResult | None,
) -> dict[str, Any]:
    merged = _merge_manifest_system_prompt(
        runtime_metadata,
        system_prompt=system_prompt,
    )
    if manifest.sandbox is None:
        return clear_manifest_sandbox_prepared_runtime_metadata(merged)
    if prepared_runtime is None:
        raise RuntimeError(
            "Manifest sandbox publish requires a prepared runtime build result."
        )
    return merge_manifest_sandbox_prepared_runtime_metadata(
        merged,
        prepared_runtime=prepared_runtime,
    )
