"""Application services for agent publish flows."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from io import BytesIO
import logging
from pathlib import PurePosixPath
import tarfile
from collections.abc import Sequence
from typing import Any, Literal, Protocol

from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import (
    AGENT_HOST_METADATA_KEY,
    MODEL_BACKEND_METADATA_KEY,
    AgentDirectModelBody,
    AgentManifest,
    AgentModelBackend,
    AgentModelBackendBody,
    AgentModelBackendResponseBody,
    AgentResponseBody,
    AgentVersionDetailResponseBody,
    AgentVersionSummaryResponseBody,
    AgentVersionsResponseBody,
    BundleFileContentResponseBody,
    BundleFileTreeEntryResponseBody,
    BundleFileTreeResponseBody,
    CreateAgentRequest,
    CreateAgentResponse,
    PublishAgentVersionRequest,
    PublishAgentVersionResponse,
    model_backend_to_dict,
    read_model_backend,
    write_model_backend,
)
from agent_host.db import (
    Agent,
    ModelRouter,
    SourceSnapshot,
    Version,
    get_version,
    list_agents_by_normalized_name_for_organization,
    list_agents_for_organization,
    lookup_agent_for_principal,
    lookup_source_snapshot_for_principal,
)
from agent_host.domain import (
    DEFAULT_MAX_SOURCE_SNAPSHOT_ARCHIVE_SIZE_BYTES,
    ExecutionBackendProvider,
    SourceSnapshotStatus,
    StorageBindingProvider,
    generate_prefixed_id,
)
from agent_host.execution.managed_keys import (
    managed_sandbox_credential_name,
    missing_managed_sandbox_credential_message,
)
from agent_host.execution.runtime.managed import SUPPORTED_MANAGED_BUILTIN_TOOLS
from agent_host.execution.runtime.prepared import (
    PreparedRuntimeBuildFailure as ExecutionPreparedRuntimeBuildFailure,
    PreparedRuntimeBuildPlatformError as ExecutionPreparedRuntimeBuildPlatformError,
    PreparedRuntimeBuildRequest,
    PreparedRuntimeBuildResult,
    PreparedRuntimeBuilder,
    PreparedRuntimeCleanupRequest,
    build_runtime_install_plan,
    merge_manifest_sandbox_prepared_runtime_metadata,
)
from agent_host.execution.storage.object_store import (
    SourceSnapshotObjectStore,
)
from agent_host.contracts.harnesses import get_harness_definition
from agent_host.contracts.managed_llm import managed_llm_credential_for
from agent_host.observability import capture_async as capture_event

from agent_host.contracts.helpers.datetimes import normalize_utc
from .bundle_inspection import LoadedBundle, load_bundle_details_from_archive_bytes
from .source_snapshot_integrity import (
    SourceSnapshotIntegrityError,
    read_verified_source_snapshot_archive,
)
from .errors import (
    AgentAccessError,
    AgentNameAmbiguousError,
    AgentNotFoundError,
    ManifestValidationError,
    OrganizationCredentialNotFoundError,
    PreparedRuntimeBuildError,
    PreparedRuntimeBuildPlatformError,
    SourceSnapshotAccessError,
    SourceSnapshotInUseError,
    SourceSnapshotNotFoundError,
    SourceSnapshotNotReadyError,
)

logger = logging.getLogger(__name__)

# Leased window during which a snapshot is protected from concurrent deletes
# while a publish is building its prepared runtime. Sized well above the
# typical E2B template build (~1 min) so transient slowdowns don't expose the
# DELETE race; self-heals if a publish process dies.
PUBLISH_LEASE_DURATION = timedelta(minutes=15)
MAX_BUNDLE_FILE_VIEW_BYTES = 1024 * 1024


@dataclass(frozen=True, slots=True)
class AgentSummary:
    """Agent fields returned by list and delete endpoints."""

    id: str
    name: str
    active_version_id: str | None
    created_at: datetime
    deleted_at: datetime | None
    publish_status: str = "ready"
    publish_failure_reason: str | None = None


@dataclass(frozen=True, slots=True)
class _ValidatedSnapshotBundle:
    bundle: LoadedBundle
    archive_bytes: bytes


@dataclass(frozen=True, slots=True)
class _BundleMember:
    path: str
    type: Literal["file", "directory"]
    size_bytes: int | None = None
    payload: bytes | None = None


class _OrganizationCredentialResolver(Protocol):
    async def resolve_one(
        self,
        organization_id: str,
        name: str,
        *,
        touch_last_used: bool = True,
    ) -> Any: ...

    async def resolve_many(
        self,
        organization_id: str,
        names: Sequence[str],
        *,
        touch_last_used: bool = True,
    ) -> dict[str, Any]: ...


class AgentPublishingService:
    """Create agents and publish immutable versions from ready snapshots."""

    def __init__(
        self,
        *,
        object_store: SourceSnapshotObjectStore,
        organization_credential_resolver: _OrganizationCredentialResolver,
        prepared_runtime_builder: PreparedRuntimeBuilder,
        max_source_snapshot_archive_size_bytes: int = DEFAULT_MAX_SOURCE_SNAPSHOT_ARCHIVE_SIZE_BYTES,
    ) -> None:
        if max_source_snapshot_archive_size_bytes <= 0:
            raise ValueError("max_source_snapshot_archive_size_bytes must be positive.")
        self._object_store = object_store
        self._organization_credential_resolver = organization_credential_resolver
        self._prepared_runtime_builder = prepared_runtime_builder
        self._max_source_snapshot_archive_size_bytes = (
            max_source_snapshot_archive_size_bytes
        )

    async def create_agent(
        self,
        session: AsyncSession,
        request: CreateAgentRequest,
        *,
        principal_id: str,
        api_key_id: str | None = None,
        user_id: str | None = None,
    ) -> CreateAgentResponse:
        """Create an agent or publish a new version by org-scoped name."""
        event_user_id = user_id or principal_id
        try:
            snapshot = await self._require_ready_snapshot(
                session, request.source_snapshot_id, principal_id=principal_id
            )
            validated_bundle = await self._load_snapshot_bundle(snapshot)
            bundle = validated_bundle.bundle
            manifest = bundle.manifest
            agent_name = _resolve_agent_name(request.name, manifest)
            agent_name_normalized = agent_name
            await self._lock_agent_name_lookup(
                session,
                organization_id=principal_id,
                name_normalized=agent_name_normalized,
            )
            matching_agents = await list_agents_by_normalized_name_for_organization(
                session,
                organization_id=principal_id,
                name_normalized=agent_name_normalized,
            )
            if len(matching_agents) > 1:
                raise AgentNameAmbiguousError(
                    name=agent_name,
                    agents=[
                        {
                            "id": agent.id,
                            "name": agent.name,
                            "created_at": agent.created_at.isoformat(),
                        }
                        for agent in matching_agents
                    ],
                )
        except Exception as exc:
            await capture_event(
                "publish.failed",
                distinct_id=event_user_id,
                organization_id=principal_id,
                properties={
                    "stage": "manifest_parse",
                    "is_new_agent": True,
                    "error_type": type(exc).__name__,
                },
            )
            raise

        if matching_agents:
            published = await self.publish_agent_version(
                session,
                PublishAgentVersionRequest(
                    agent_id=matching_agents[0].id,
                    source_snapshot_id=request.source_snapshot_id,
                    runtime_metadata=request.runtime_metadata,
                ),
                principal_id=principal_id,
                api_key_id=api_key_id,
                user_id=user_id,
            )
            return CreateAgentResponse(
                agent_id=published.agent_id,
                version_id=published.version_id,
                active_version_id=published.version_id,
            )

        try:
            await self._acquire_publish_lease(session, snapshot.id)
            requested_runtime_metadata = _resolve_requested_runtime_metadata(
                request.runtime_metadata,
                prior_runtime_metadata=None,
                manifest=manifest,
            )
            model_backend = await _validate_model_backend(
                session,
                principal_id=principal_id,
                runtime_metadata=requested_runtime_metadata,
            )
            await self._validate_manifest_credentials(
                principal_id=principal_id,
                manifest=manifest,
                model_backend=model_backend,
            )
            # Resolve/touch credentials before taking the name lock. Some resolver
            # implementations commit the touch, which would otherwise release the
            # transaction-scoped advisory lock before the new agent is persisted.
            provider_api_key = await self._resolve_manifest_sandbox_api_key(
                principal_id=principal_id,
                manifest=manifest,
                touch_last_used=True,
            )
            # _acquire_publish_lease commits so the lease is visible to concurrent
            # snapshot deletes. That commit releases transaction-scoped advisory
            # locks, so reacquire the org/name lock for the rest of the create
            # decision and re-check before we build/persist a new agent.
            await self._lock_agent_name_lookup(
                session,
                organization_id=principal_id,
                name_normalized=agent_name_normalized,
            )
            matching_agents = await list_agents_by_normalized_name_for_organization(
                session,
                organization_id=principal_id,
                name_normalized=agent_name_normalized,
            )
            if len(matching_agents) > 1:
                raise AgentNameAmbiguousError(
                    name=agent_name,
                    agents=[
                        {
                            "id": agent.id,
                            "name": agent.name,
                            "created_at": agent.created_at.isoformat(),
                        }
                        for agent in matching_agents
                    ],
                )
            if matching_agents:
                matching_agent_id = matching_agents[0].id
                await session.rollback()
                published = await self.publish_agent_version(
                    session,
                    PublishAgentVersionRequest(
                        agent_id=matching_agent_id,
                        source_snapshot_id=request.source_snapshot_id,
                        runtime_metadata=request.runtime_metadata,
                    ),
                    principal_id=principal_id,
                    api_key_id=api_key_id,
                    user_id=user_id,
                )
                return CreateAgentResponse(
                    agent_id=published.agent_id,
                    version_id=published.version_id,
                    active_version_id=published.version_id,
                )
            await capture_event(
                "publish.started",
                distinct_id=event_user_id,
                organization_id=principal_id,
                properties={
                    "is_new_agent": True,
                    "source_snapshot_id": request.source_snapshot_id,
                },
            )
            await capture_event(
                "publish.manifest_parsed",
                distinct_id=event_user_id,
                organization_id=principal_id,
                properties=_manifest_properties(
                    manifest=manifest,
                    is_new_agent=True,
                ),
            )
        except Exception as exc:
            await self._release_publish_lease(session, snapshot.id)
            await capture_event(
                "publish.failed",
                distinct_id=event_user_id,
                organization_id=principal_id,
                properties={
                    "stage": "manifest_parse",
                    "is_new_agent": True,
                    "error_type": type(exc).__name__,
                },
            )
            raise

        agent_id = generate_prefixed_id("agt")
        version_id = generate_prefixed_id("ver")
        snapshot_id = snapshot.id
        state_object_key = snapshot.object_key
        source_metadata = self._build_source_metadata(snapshot)
        manifest_json = manifest.to_dict()
        prepared_runtime: PreparedRuntimeBuildResult | None = None
        try:
            prepared_runtime = await self._build_prepared_runtime(
                _build_prepared_runtime_request(
                    version_id=version_id,
                    source_archive_bytes=validated_bundle.archive_bytes,
                    manifest=manifest,
                    provider_api_key=provider_api_key,
                )
            )
            runtime_metadata = _finalize_runtime_metadata(
                requested_runtime_metadata,
                manifest=manifest,
                system_prompt=bundle.system_prompt,
                agents_md=bundle.agents_md,
                prepared_runtime=prepared_runtime,
            )
            await capture_event(
                "publish.runtime_metadata_finalized",
                distinct_id=event_user_id,
                organization_id=principal_id,
                properties={
                    "is_new_agent": True,
                    "sandbox_provider": (
                        ExecutionBackendProvider.E2B
                        if manifest.sandbox is None
                        else manifest.sandbox.provider
                    ),
                },
            )

            agent = Agent(
                id=agent_id,
                name=agent_name,
                organization_id=principal_id,
            )
            version = Version(
                id=version_id,
                agent=agent,
                source_snapshot_id=snapshot_id,
                manifest_json=manifest_json,
                source_bundle_key=state_object_key,
                source_metadata=source_metadata,
                runtime_metadata_json=runtime_metadata,
                created_by_api_key_id=api_key_id,
            )
            session.add_all([agent, version])
            try:
                await session.flush()
            except IntegrityError as exc:
                await session.rollback()
                raise SourceSnapshotInUseError(
                    f"Source snapshot {snapshot_id!r} was deleted before publish "
                    "could commit; please retry with a fresh snapshot."
                ) from exc
            agent.active_version_id = version.id
            await session.commit()
        except Exception as exc:
            await session.rollback()
            await self._release_publish_lease(session, snapshot_id)
            await self._cleanup_failed_prepared_runtime(
                principal_id=principal_id,
                version_id=version_id,
                manifest=manifest,
                prepared_runtime=prepared_runtime,
            )
            await capture_event(
                "publish.failed",
                distinct_id=event_user_id,
                organization_id=principal_id,
                properties={
                    "stage": (
                        "prepared_runtime_build"
                        if prepared_runtime is None
                        else "commit"
                    ),
                    "is_new_agent": True,
                    "error_type": type(exc).__name__,
                },
            )
            raise

        await capture_event(
            "publish.completed",
            distinct_id=event_user_id,
            organization_id=principal_id,
            properties={
                "is_new_agent": True,
                "agent_id": agent.id,
                "version_id": version.id,
            },
        )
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
        user_id: str | None = None,
    ) -> PublishAgentVersionResponse:
        """Publish a new version for an existing agent."""
        event_user_id = user_id or principal_id
        await capture_event(
            "publish.started",
            distinct_id=event_user_id,
            organization_id=principal_id,
            properties={
                "is_new_agent": False,
                "agent_id": request.agent_id,
                "source_snapshot_id": request.source_snapshot_id,
            },
        )
        leased_snapshot_id: str | None = None
        try:
            agent = await self._require_publishable_agent(
                session,
                request.agent_id,
                principal_id=principal_id,
            )

            snapshot = await self._require_ready_snapshot(
                session, request.source_snapshot_id, principal_id=principal_id
            )
            await self._acquire_publish_lease(session, snapshot.id)
            leased_snapshot_id = snapshot.id
            validated_bundle = await self._load_snapshot_bundle(snapshot)
            bundle = validated_bundle.bundle
            manifest = bundle.manifest
            prior_runtime_metadata: dict[str, Any] | None = None
            if agent.active_version_id is not None:
                _, prior_runtime_metadata = await self._get_active_version_data(
                    session, agent
                )
            requested_runtime_metadata = _resolve_requested_runtime_metadata(
                request.runtime_metadata,
                prior_runtime_metadata=prior_runtime_metadata,
                manifest=manifest,
            )
            model_backend = await _validate_model_backend(
                session,
                principal_id=principal_id,
                runtime_metadata=requested_runtime_metadata,
            )
            await self._validate_manifest_credentials(
                principal_id=principal_id,
                manifest=manifest,
                model_backend=model_backend,
            )
            await capture_event(
                "publish.manifest_parsed",
                distinct_id=event_user_id,
                organization_id=principal_id,
                properties=_manifest_properties(
                    manifest=manifest,
                    is_new_agent=False,
                    agent_id=request.agent_id,
                ),
            )
        except Exception as exc:
            if leased_snapshot_id is not None:
                await self._release_publish_lease(session, leased_snapshot_id)
            await capture_event(
                "publish.failed",
                distinct_id=event_user_id,
                organization_id=principal_id,
                properties={
                    "stage": "manifest_parse",
                    "is_new_agent": False,
                    "agent_id": request.agent_id,
                    "error_type": type(exc).__name__,
                },
            )
            raise
        version_id = generate_prefixed_id("ver")
        agent_id = agent.id
        snapshot_id = snapshot.id
        state_object_key = snapshot.object_key
        source_metadata = self._build_source_metadata(snapshot)
        manifest_json = manifest.to_dict()
        prepared_runtime: PreparedRuntimeBuildResult | None = None
        try:
            provider_api_key = await self._resolve_manifest_sandbox_api_key(
                principal_id=principal_id,
                manifest=manifest,
                touch_last_used=True,
            )
            prepared_runtime = await self._build_prepared_runtime(
                _build_prepared_runtime_request(
                    version_id=version_id,
                    source_archive_bytes=validated_bundle.archive_bytes,
                    manifest=manifest,
                    provider_api_key=provider_api_key,
                )
            )
            runtime_metadata = _finalize_runtime_metadata(
                requested_runtime_metadata,
                manifest=manifest,
                system_prompt=bundle.system_prompt,
                agents_md=bundle.agents_md,
                prepared_runtime=prepared_runtime,
            )
            await capture_event(
                "publish.runtime_metadata_finalized",
                distinct_id=event_user_id,
                organization_id=principal_id,
                properties={
                    "is_new_agent": False,
                    "agent_id": agent_id,
                    "sandbox_provider": (
                        ExecutionBackendProvider.E2B
                        if manifest.sandbox is None
                        else manifest.sandbox.provider
                    ),
                },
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
                source_bundle_key=state_object_key,
                source_metadata=source_metadata,
                runtime_metadata_json=runtime_metadata,
                created_by_api_key_id=api_key_id,
            )
            session.add(version)
            try:
                await session.flush()
            except IntegrityError as exc:
                await session.rollback()
                raise SourceSnapshotInUseError(
                    f"Source snapshot {snapshot_id!r} was deleted before publish "
                    "could commit; please retry with a fresh snapshot."
                ) from exc
            persisted_agent.active_version_id = version.id
            await session.commit()
        except Exception as exc:
            await session.rollback()
            await self._release_publish_lease(session, snapshot_id)
            await self._cleanup_failed_prepared_runtime(
                principal_id=principal_id,
                version_id=version_id,
                manifest=manifest,
                prepared_runtime=prepared_runtime,
            )
            await capture_event(
                "publish.failed",
                distinct_id=event_user_id,
                organization_id=principal_id,
                properties={
                    "stage": (
                        "prepared_runtime_build"
                        if prepared_runtime is None
                        else "commit"
                    ),
                    "is_new_agent": False,
                    "agent_id": agent_id,
                    "error_type": type(exc).__name__,
                },
            )
            raise

        await capture_event(
            "publish.completed",
            distinct_id=event_user_id,
            organization_id=principal_id,
            properties={
                "is_new_agent": False,
                "agent_id": agent_id,
                "version_id": version.id,
            },
        )
        return PublishAgentVersionResponse(
            agent_id=agent_id,
            version_id=version.id,
        )

    async def _lock_agent_name_lookup(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
        name_normalized: str,
    ) -> None:
        """Serialize deploy-by-name decisions for one org/name on Postgres."""
        bind = session.get_bind()
        if bind is None or bind.dialect.name != "postgresql":
            return
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
            {"lock_key": f"agent-name:{organization_id}:{name_normalized}"},
        )

    async def list_agents(
        self,
        session: AsyncSession,
        *,
        principal_id: str,
    ) -> list[AgentSummary]:
        """List non-deleted agents owned by the caller's organization."""
        agents = await list_agents_for_organization(
            session,
            organization_id=principal_id,
        )
        return [_build_agent_summary(agent) for agent in agents]

    async def list_agent_versions(
        self,
        session: AsyncSession,
        *,
        agent_id: str,
        principal_id: str,
    ) -> AgentVersionsResponseBody:
        """List immutable published versions for one accessible agent."""
        agent = await self._require_publishable_agent(
            session,
            agent_id,
            principal_id=principal_id,
        )
        result = await session.execute(
            select(Version)
            .where(Version.agent_id == agent.id)
            .order_by(Version.created_at.desc(), Version.id.desc())
        )
        versions = list(result.scalars())
        return AgentVersionsResponseBody(
            agent=_build_agent_response_body(agent),
            versions=[
                _build_version_response_body(agent, version) for version in versions
            ],
        )

    async def get_agent_version(
        self,
        session: AsyncSession,
        *,
        agent_id: str,
        version_id: str,
        principal_id: str,
    ) -> AgentVersionDetailResponseBody:
        """Return metadata for one immutable published version."""
        agent, version = await self._require_accessible_agent_version(
            session,
            agent_id=agent_id,
            version_id=version_id,
            principal_id=principal_id,
        )
        return AgentVersionDetailResponseBody(
            agent=_build_agent_response_body(agent),
            version=_build_version_response_body(agent, version),
            manifest=deepcopy(version.manifest_json),
            source_metadata=deepcopy(version.source_metadata),
        )

    async def get_agent_model_backend(
        self,
        session: AsyncSession,
        *,
        agent_id: str,
        principal_id: str,
    ) -> AgentModelBackendResponseBody:
        """Return the active version's model backend selection."""
        agent = await self._require_publishable_agent(
            session,
            agent_id,
            principal_id=principal_id,
        )
        version = await self._require_model_backend_active_version(session, agent)
        return _build_model_backend_response(agent, version)

    async def update_agent_model_backend(
        self,
        session: AsyncSession,
        *,
        agent_id: str,
        principal_id: str,
        backend: AgentModelBackend,
        api_key_id: str | None = None,
        user_id: str | None = None,
    ) -> AgentModelBackendResponseBody:
        """Publish a new active version with an updated model backend."""
        agent = await self._require_publishable_agent(
            session,
            agent_id,
            principal_id=principal_id,
        )
        active_version = await self._require_model_backend_active_version(
            session, agent
        )
        if active_version.source_snapshot_id is None:
            raise ManifestValidationError(
                "Active agent version does not have a source snapshot to republish."
            )
        runtime_metadata = write_model_backend(
            active_version.runtime_metadata_json,
            backend,
            include_direct=True,
        )
        published = await self.publish_agent_version(
            session,
            PublishAgentVersionRequest(
                agent_id=agent.id,
                source_snapshot_id=active_version.source_snapshot_id,
                runtime_metadata=runtime_metadata,
            ),
            principal_id=principal_id,
            api_key_id=api_key_id,
            user_id=user_id,
        )
        version = await get_version(session, version_id=published.version_id)
        if version is None:
            raise RuntimeError(
                f"Published version {published.version_id!r} was not found."
            )
        refreshed_agent = await session.get(Agent, agent.id)
        if refreshed_agent is None:
            raise RuntimeError(f"Agent {agent.id!r} was not found after publish.")
        return _build_model_backend_response(refreshed_agent, version)

    async def list_agent_version_bundle_files(
        self,
        session: AsyncSession,
        *,
        agent_id: str,
        version_id: str,
        principal_id: str,
    ) -> BundleFileTreeResponseBody:
        """List the read-only uploaded source bundle files for a version."""
        _agent, version = await self._require_accessible_agent_version(
            session,
            agent_id=agent_id,
            version_id=version_id,
            principal_id=principal_id,
        )
        members = _load_bundle_members(
            await self._read_version_archive(session, version)
        )
        entries = _build_bundle_tree_entries(members)
        return BundleFileTreeResponseBody(version_id=version.id, files=entries)

    async def get_agent_version_bundle_file(
        self,
        session: AsyncSession,
        *,
        agent_id: str,
        version_id: str,
        path: str,
        principal_id: str,
    ) -> BundleFileContentResponseBody:
        """Return one UTF-8 file from a published version's source bundle."""
        path = _normalize_bundle_file_request_path(path)
        _agent, version = await self._require_accessible_agent_version(
            session,
            agent_id=agent_id,
            version_id=version_id,
            principal_id=principal_id,
        )
        members = _load_bundle_members(
            await self._read_version_archive(session, version),
            payload_path=path,
        )
        member = members.get(path)
        if member is None or member.type != "file" or member.payload is None:
            raise FileNotFoundError(f"Bundle file {path!r} was not found.")
        if len(member.payload) > MAX_BUNDLE_FILE_VIEW_BYTES:
            raise ValueError(
                f"Bundle file {path!r} is too large to view in the dashboard."
            )
        try:
            content = member.payload.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError(f"Bundle file {path!r} is not valid UTF-8 text.") from exc
        return BundleFileContentResponseBody(
            path=path,
            content=content,
            size_bytes=len(member.payload),
        )

    async def delete_agent(
        self,
        session: AsyncSession,
        *,
        agent_id: str,
        principal_id: str,
    ) -> AgentSummary:
        """Soft-delete one agent owned by the caller. Idempotent."""
        lookup = await lookup_agent_for_principal(
            session,
            agent_id=agent_id,
            principal_id=principal_id,
            include_deleted=True,
        )
        if lookup.record is None:
            if not lookup.exists:
                raise AgentNotFoundError(f"Unknown agent {agent_id!r}.")
            raise AgentAccessError(
                f"Organization {principal_id!r} cannot delete agent {agent_id!r}."
            )
        agent = lookup.record
        if agent.deleted_at is None:
            agent.deleted_at = datetime.now(tz=UTC)
            await session.commit()
        return _build_agent_summary(agent)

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

    @staticmethod
    async def _acquire_publish_lease(
        session: AsyncSession,
        source_snapshot_id: str,
    ) -> None:
        """Mark a snapshot as actively being published to block concurrent deletes."""
        expires_at = datetime.now(tz=UTC) + PUBLISH_LEASE_DURATION
        result = await session.execute(
            update(SourceSnapshot)
            .where(SourceSnapshot.id == source_snapshot_id)
            .values(publish_lease_expires_at=expires_at)
        )
        if result.rowcount == 0:
            raise SourceSnapshotNotFoundError(
                f"Source snapshot {source_snapshot_id!r} disappeared before publish "
                "could acquire a lease."
            )
        await session.commit()

    @staticmethod
    async def _release_publish_lease(
        session: AsyncSession,
        source_snapshot_id: str,
    ) -> None:
        """Clear a publish lease on failure so retries and deletes proceed quickly."""
        try:
            await session.execute(
                update(SourceSnapshot)
                .where(SourceSnapshot.id == source_snapshot_id)
                .values(publish_lease_expires_at=None)
            )
            await session.commit()
        except Exception:
            logger.warning(
                "publish.release_lease_failed",
                extra={"source_snapshot_id": source_snapshot_id},
                exc_info=True,
            )
            await session.rollback()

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

    async def _validate_manifest_credentials(
        self,
        *,
        principal_id: str,
        manifest: AgentManifest,
        model_backend: AgentModelBackend | None = None,
    ) -> None:
        """Verify explicit BYOK credentials and managed defaults before publish."""
        names: list[str] = []
        harness = getattr(manifest, "harness", None)
        definition = None if harness is None else get_harness_definition(harness.kind)
        router_backed = model_backend is not None and model_backend.kind == "router"
        if manifest.llm is None:
            if not router_backed and (definition is None or definition.requires_llm):
                raise ManifestValidationError("manifest.llm is required.")
        elif not router_backed:
            for option_id, llm_option in manifest.llm.options.items():
                if llm_option.api_key_secret is None:
                    if llm_option.base_url is not None:
                        continue
                    managed_credential = managed_llm_credential_for(
                        llm_option.provider,
                        llm_option.model,
                    )
                    self._require_managed_key(
                        managed_credential.name,
                        f"manifest llm option {option_id!r} omits api_key_secret, but managed "
                        f"{managed_credential.provider_label} credentials are not configured.",
                    )
                else:
                    names.append(llm_option.api_key_secret)

        sandbox_provider = _manifest_sandbox_provider(manifest)
        if manifest.sandbox is None or manifest.sandbox.provider_api_key_secret is None:
            self._require_managed_key(
                managed_sandbox_credential_name(sandbox_provider),
                missing_managed_sandbox_credential_message(sandbox_provider),
            )
        else:
            names.append(manifest.sandbox.provider_api_key_secret)
        if manifest.sandbox is not None:
            names.extend(manifest.sandbox.secrets)
        if not names:
            return
        try:
            await _resolve_explicit_many(
                self._organization_credential_resolver,
                principal_id,
                names,
                touch_last_used=False,
            )
        except (OrganizationCredentialNotFoundError, ValueError) as exc:
            raise ManifestValidationError(str(exc)) from exc

    def _require_managed_key(self, name: str, message: str) -> str:
        managed_key_for = getattr(
            self._organization_credential_resolver, "managed_key_for", None
        )
        value = managed_key_for(name) if callable(managed_key_for) else None
        if not isinstance(value, str) or not value.strip():
            raise ManifestValidationError(message)
        return value.strip()

    async def _require_active_version(
        self, session: AsyncSession, agent: Agent
    ) -> Version:
        if agent.active_version_id is None:
            raise RuntimeError(f"Agent {agent.id!r} does not have an active version.")

        version = await get_version(session, version_id=agent.active_version_id)
        if version is None:
            raise RuntimeError(
                f"Active version {agent.active_version_id!r} for agent "
                f"{agent.id!r} was not found."
            )
        return version

    async def _require_model_backend_active_version(
        self, session: AsyncSession, agent: Agent
    ) -> Version:
        try:
            return await self._require_active_version(session, agent)
        except RuntimeError as exc:
            raise ManifestValidationError(str(exc)) from exc

    async def _get_active_version_data(
        self, session: AsyncSession, agent: Agent
    ) -> tuple[AgentManifest, dict[str, Any] | None]:
        version = await self._require_active_version(session, agent)
        return (
            AgentManifest.from_stored_object(version.manifest_json),
            version.runtime_metadata_json,
        )

    async def _load_snapshot_bundle(
        self,
        snapshot: SourceSnapshot,
    ) -> _ValidatedSnapshotBundle:
        try:
            archive_bytes_value = await read_verified_source_snapshot_archive(
                self._object_store,
                snapshot,
                max_size_bytes=self._max_source_snapshot_archive_size_bytes,
            )
        except (FileNotFoundError, SourceSnapshotIntegrityError) as exc:
            raise SourceSnapshotNotReadyError(
                f"Snapshot {snapshot.id!r} failed integrity verification."
            ) from exc
        bundle = load_bundle_details_from_archive_bytes(archive_bytes_value)
        return _ValidatedSnapshotBundle(
            bundle=bundle,
            archive_bytes=archive_bytes_value,
        )

    async def _build_prepared_runtime(
        self,
        request: PreparedRuntimeBuildRequest,
    ) -> PreparedRuntimeBuildResult:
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
        manifest: AgentManifest,
        prepared_runtime: PreparedRuntimeBuildResult,
    ) -> None:
        provider_api_key = await self._resolve_manifest_sandbox_api_key(
            principal_id=principal_id,
            manifest=manifest,
            touch_last_used=False,
        )
        await self._prepared_runtime_builder.delete_prepared_runtime(
            PreparedRuntimeCleanupRequest(
                provider=prepared_runtime.provider,
                prepared_ref=prepared_runtime.prepared_ref,
                provider_api_key=provider_api_key,
                metadata_json=prepared_runtime.metadata_json,
            )
        )

    async def _cleanup_failed_prepared_runtime(
        self,
        *,
        principal_id: str,
        version_id: str,
        manifest: AgentManifest,
        prepared_runtime: PreparedRuntimeBuildResult | None,
    ) -> None:
        if prepared_runtime is None:
            return
        try:
            await self._delete_prepared_runtime(
                principal_id=principal_id,
                manifest=manifest,
                prepared_runtime=prepared_runtime,
            )
        except Exception:
            logger.warning(
                "publish.prepared_runtime_cleanup_failed",
                extra={
                    "version_id": version_id,
                    "prepared_ref": prepared_runtime.prepared_ref,
                },
                exc_info=True,
            )

    async def _resolve_manifest_sandbox_api_key(
        self,
        *,
        principal_id: str,
        manifest: AgentManifest,
        touch_last_used: bool,
    ) -> str:
        try:
            credential_name = (
                None
                if manifest.sandbox is None
                else manifest.sandbox.provider_api_key_secret
            )
            if credential_name is None:
                sandbox_provider = _manifest_sandbox_provider(manifest)
                return self._require_managed_key(
                    managed_sandbox_credential_name(sandbox_provider),
                    missing_managed_sandbox_credential_message(sandbox_provider),
                )
            credential = await _resolve_explicit_one(
                self._organization_credential_resolver,
                principal_id,
                credential_name,
                touch_last_used=touch_last_used,
            )
        except ManifestValidationError as exc:
            raise PreparedRuntimeBuildError(str(exc)) from exc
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

    async def _require_accessible_agent_version(
        self,
        session: AsyncSession,
        *,
        agent_id: str,
        version_id: str,
        principal_id: str,
    ) -> tuple[Agent, Version]:
        agent = await self._require_publishable_agent(
            session,
            agent_id,
            principal_id=principal_id,
        )
        version = await session.get(Version, version_id)
        if version is None or version.agent_id != agent.id:
            raise AgentNotFoundError(
                f"Unknown version {version_id!r} for agent {agent_id!r}."
            )
        return agent, version

    async def _read_version_archive(
        self,
        session: AsyncSession,
        version: Version,
    ) -> bytes:
        if version.source_snapshot_id is None:
            raise RuntimeError(f"Version {version.id!r} is missing a source snapshot.")
        snapshot = await session.get(SourceSnapshot, version.source_snapshot_id)
        if snapshot is None:
            raise RuntimeError(
                f"Version {version.id!r} references missing source snapshot "
                f"{version.source_snapshot_id!r}."
            )
        try:
            return await read_verified_source_snapshot_archive(
                self._object_store,
                snapshot,
                max_size_bytes=self._max_source_snapshot_archive_size_bytes,
                object_key=version.source_bundle_key or snapshot.object_key,
            )
        except (FileNotFoundError, SourceSnapshotIntegrityError) as exc:
            raise SourceSnapshotNotReadyError(
                f"Snapshot {snapshot.id!r} failed integrity verification."
            ) from exc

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


def _build_agent_summary(agent: Agent) -> AgentSummary:
    return AgentSummary(
        id=agent.id,
        name=agent.name,
        active_version_id=agent.active_version_id,
        created_at=normalize_utc(agent.created_at),
        deleted_at=normalize_utc(agent.deleted_at),
        publish_status=agent.publish_status,
        publish_failure_reason=agent.publish_failure_reason,
    )


def _build_agent_response_body(agent: Agent) -> AgentResponseBody:
    return AgentResponseBody(
        id=agent.id,
        name=agent.name,
        active_version_id=agent.active_version_id,
        created_at=normalize_utc(agent.created_at),
        deleted_at=normalize_utc(agent.deleted_at),
        publish_status=agent.publish_status,
        publish_failure_reason=agent.publish_failure_reason,
    )


def _build_version_response_body(
    agent: Agent,
    version: Version,
) -> AgentVersionSummaryResponseBody:
    source_metadata = deepcopy(version.source_metadata)
    archive_sha256 = None
    size_bytes = None
    if isinstance(source_metadata, dict):
        archive_sha256_value = source_metadata.get("archive_sha256")
        if isinstance(archive_sha256_value, str):
            archive_sha256 = archive_sha256_value
        size_bytes_value = source_metadata.get("size_bytes")
        if isinstance(size_bytes_value, int):
            size_bytes = size_bytes_value
    return AgentVersionSummaryResponseBody(
        id=version.id,
        agent_id=version.agent_id,
        source_snapshot_id=version.source_snapshot_id,
        created_at=normalize_utc(version.created_at),
        created_by_api_key_id=version.created_by_api_key_id,
        is_active=agent.active_version_id == version.id,
        source_metadata=source_metadata,
        archive_sha256=archive_sha256,
        size_bytes=size_bytes,
    )


def _build_model_backend_response(
    agent: Agent,
    version: Version,
) -> AgentModelBackendResponseBody:
    try:
        backend = read_model_backend(version.runtime_metadata_json)
    except ValueError as exc:
        raise ManifestValidationError(str(exc)) from exc
    return AgentModelBackendResponseBody(
        agent_id=agent.id,
        active_version_id=version.id,
        backend=AgentModelBackendBody(**model_backend_to_dict(backend)),
        direct_model=_direct_model_body(version.manifest_json),
    )


def _direct_model_body(manifest_json: object) -> AgentDirectModelBody | None:
    try:
        manifest = AgentManifest.from_stored_object(manifest_json)
    except ValueError:
        return None
    if manifest.llm is None:
        return None
    option = manifest.llm.default_option
    return AgentDirectModelBody(
        provider=option.provider,
        model=option.model,
        llm_id=option.id,
    )


def _resolve_requested_runtime_metadata(
    request_runtime_metadata: dict[str, Any] | None,
    *,
    prior_runtime_metadata: dict[str, Any] | None,
    manifest: AgentManifest,
) -> dict[str, Any] | None:
    base_metadata = (
        request_runtime_metadata
        if request_runtime_metadata is not None
        else prior_runtime_metadata
    )
    if _metadata_has_model_routing_selection(request_runtime_metadata):
        return request_runtime_metadata
    if _metadata_selects_manifest_model(prior_runtime_metadata):
        prior_selection = read_model_backend(prior_runtime_metadata)
        return write_model_backend(base_metadata, prior_selection, include_direct=True)
    if manifest.model_backend is None:
        return base_metadata
    return write_model_backend(base_metadata, manifest.model_backend)


def _metadata_has_model_routing_selection(
    runtime_metadata: dict[str, Any] | None,
) -> bool:
    if not isinstance(runtime_metadata, dict):
        return False
    agent_host = runtime_metadata.get(AGENT_HOST_METADATA_KEY)
    return isinstance(agent_host, dict) and MODEL_BACKEND_METADATA_KEY in agent_host


def _metadata_selects_manifest_model(runtime_metadata: dict[str, Any] | None) -> bool:
    if not isinstance(runtime_metadata, dict):
        return False
    agent_host = runtime_metadata.get(AGENT_HOST_METADATA_KEY)
    if not isinstance(agent_host, dict):
        return False
    selection = agent_host.get(MODEL_BACKEND_METADATA_KEY)
    return isinstance(selection, dict) and selection.get("kind") == "direct"


async def _validate_model_backend(
    session: AsyncSession,
    *,
    principal_id: str,
    runtime_metadata: dict[str, Any] | None,
) -> AgentModelBackend:
    try:
        backend = read_model_backend(runtime_metadata)
    except ValueError as exc:
        raise ManifestValidationError(str(exc)) from exc
    if backend.kind == "direct":
        return backend
    if backend.router_id is None:
        raise ManifestValidationError("Router model backends require router_id.")
    router = await session.get(ModelRouter, backend.router_id)
    if (
        router is None
        or router.organization_id != principal_id
        or router.deleted_at is not None
    ):
        raise ManifestValidationError(f"Unknown router {backend.router_id!r}.")
    return backend


def _load_bundle_members(
    archive_bytes: bytes,
    *,
    payload_path: str | None = None,
) -> dict[str, _BundleMember]:
    members: dict[str, _BundleMember] = {}
    with tarfile.open(fileobj=BytesIO(archive_bytes), mode="r:gz") as archive:
        for member in archive.getmembers():
            path = _normalize_archive_member_path(member)
            if member.isdir():
                members[path] = _BundleMember(path=path, type="directory")
                continue
            payload = None
            if payload_path == path:
                extracted = archive.extractfile(member)
                if extracted is None:
                    raise ValueError(
                        f"Archive member {member.name!r} had no file payload."
                    )
                with extracted:
                    payload = extracted.read(MAX_BUNDLE_FILE_VIEW_BYTES + 1)
            members[path] = _BundleMember(
                path=path,
                type="file",
                size_bytes=member.size,
                payload=payload,
            )
    return members


def _build_bundle_tree_entries(
    members: dict[str, _BundleMember],
) -> list[BundleFileTreeEntryResponseBody]:
    directories: set[str] = set()
    for path in members:
        current = PurePosixPath(path).parent
        while current.as_posix() != ".":
            directories.add(current.as_posix())
            current = current.parent

    entries_by_path: dict[str, BundleFileTreeEntryResponseBody] = {}
    for directory in sorted(directories):
        entries_by_path[directory] = BundleFileTreeEntryResponseBody(
            path=directory, type="directory"
        )
    for member in sorted(members.values(), key=lambda item: item.path):
        entries_by_path[member.path] = BundleFileTreeEntryResponseBody(
            path=member.path,
            type=member.type,
            size_bytes=member.size_bytes,
        )
    return sorted(entries_by_path.values(), key=lambda entry: (entry.path, entry.type))


def _normalize_archive_member_path(member: tarfile.TarInfo) -> str:
    normalized = PurePosixPath(member.name)
    if normalized.is_absolute() or ".." in normalized.parts:
        raise ValueError(f"Invalid archive member path {member.name!r}.")
    if member.issym() or member.islnk():
        raise ValueError(f"Archive member {member.name!r} cannot be a link.")
    if not (member.isfile() or member.isdir()):
        raise ValueError(
            f"Archive member {member.name!r} must be a regular file or directory."
        )
    path = normalized.as_posix()
    if not path or path == ".":
        raise ValueError(f"Invalid archive member path {member.name!r}.")
    return path.rstrip("/")


def _normalize_bundle_file_request_path(path: str) -> str:
    stripped = path.strip()
    normalized = PurePosixPath(stripped)
    if (
        not stripped
        or normalized.is_absolute()
        or ".." in normalized.parts
        or normalized.as_posix() in {"", "."}
    ):
        raise ValueError("Bundle file path must be a relative file path.")
    return normalized.as_posix()


def _resolve_agent_name(explicit_name: str | None, manifest: AgentManifest) -> str:
    manifest_name = manifest.name.strip() if isinstance(manifest.name, str) else None
    override = explicit_name.strip() if isinstance(explicit_name, str) else None
    if override and manifest_name and override != manifest_name:
        raise ManifestValidationError(
            f"Request name {override!r} did not match manifest.name {manifest_name!r}."
        )
    if override:
        return override
    if manifest_name:
        return manifest_name
    raise ManifestValidationError("Agent name is required (set manifest.name).")


async def _resolve_explicit_one(
    resolver: _OrganizationCredentialResolver,
    organization_id: str,
    name: str,
    *,
    touch_last_used: bool,
) -> Any:
    resolve_explicit_one = getattr(resolver, "resolve_explicit_one", None)
    if callable(resolve_explicit_one):
        return await resolve_explicit_one(
            organization_id, name, touch_last_used=touch_last_used
        )
    return await resolver.resolve_one(
        organization_id, name, touch_last_used=touch_last_used
    )


async def _resolve_explicit_many(
    resolver: _OrganizationCredentialResolver,
    organization_id: str,
    names: Sequence[str],
    *,
    touch_last_used: bool,
) -> dict[str, Any]:
    resolve_explicit_many = getattr(resolver, "resolve_explicit_many", None)
    if callable(resolve_explicit_many):
        return await resolve_explicit_many(
            organization_id, names, touch_last_used=touch_last_used
        )
    return await resolver.resolve_many(
        organization_id, names, touch_last_used=touch_last_used
    )


def _manifest_properties(
    *,
    manifest: AgentManifest,
    is_new_agent: bool,
    agent_id: str | None = None,
) -> dict[str, Any]:
    properties: dict[str, Any] = {
        "is_new_agent": is_new_agent,
        "harness": None if manifest.harness is None else manifest.harness.kind,
        "builtin_tool_count": len(manifest.built_in_tools),
        "custom_tool_count": len(manifest.custom_tools),
        "builtin_tools": sorted({tool.name for tool in manifest.built_in_tools}),
    }
    if agent_id is not None:
        properties["agent_id"] = agent_id
    return properties


def _manifest_sandbox_provider(manifest: AgentManifest) -> ExecutionBackendProvider:
    if manifest.sandbox is None:
        return ExecutionBackendProvider.E2B
    return manifest.sandbox.provider


def _build_prepared_runtime_request(
    *,
    version_id: str,
    source_archive_bytes: bytes,
    manifest: AgentManifest,
    provider_api_key: str,
) -> PreparedRuntimeBuildRequest:
    sandbox = manifest.sandbox
    resources = None if sandbox is None else sandbox.resources
    if manifest.harness is None:
        raise RuntimeError("Manifest harness is required.")
    install_plan = build_runtime_install_plan(manifest.harness)
    host_tool_runtimes = tuple(
        sorted(
            {
                *install_plan.host_tool_runtimes,
                *_collect_host_tool_runtimes(manifest),
            }
        )
    )
    return PreparedRuntimeBuildRequest(
        version_id=version_id,
        source_archive_bytes=source_archive_bytes,
        dockerfile_path=None if sandbox is None else sandbox.dockerfile,
        provider=(
            ExecutionBackendProvider.E2B if sandbox is None else sandbox.provider
        ),
        provider_api_key=provider_api_key,
        host_tool_runtimes=host_tool_runtimes,
        install_pi_runtime=install_plan.install_pi_runtime,
        sandbox_runtimes=_sandbox_runtimes(sandbox),
        apt_packages=()
        if sandbox is None or sandbox.packages is None
        else sandbox.packages.apt,
        setup_script=None
        if sandbox is None or sandbox.setup is None
        else sandbox.setup.script,
        cpu_count=None if resources is None else resources.cpu,
        memory_mb=None if resources is None else resources.memory_mb,
        storage_fuse_provider=StorageBindingProvider.GCS
        if sandbox is not None and sandbox.storage_binding is not None
        else None,
    )


def _collect_host_tool_runtimes(manifest: AgentManifest) -> tuple[str, ...]:
    return tuple(
        sorted(
            {
                tool.runtime
                for tool in manifest.custom_tools
                if tool.execution_mode == "main" and tool.runtime is not None
            }
        )
    )


def _sandbox_runtimes(sandbox: Any) -> dict[str, str] | None:
    if sandbox is None or sandbox.runtimes is None:
        return None
    payload = sandbox.runtimes.to_dict()
    return payload or None


def _merge_manifest_system_prompt(
    runtime_metadata: dict[str, Any] | None,
    *,
    system_prompt: str,
) -> dict[str, Any]:
    return _set_managed_resource(
        runtime_metadata, key="system_prompt", value=system_prompt
    )


def _merge_manifest_agents_md(
    runtime_metadata: dict[str, Any] | None,
    *,
    agents_md: str,
) -> dict[str, Any]:
    return _set_managed_resource(runtime_metadata, key="agents_md", value=agents_md)


def _merge_manifest_extensions(
    runtime_metadata: dict[str, Any] | None,
    *,
    manifest: AgentManifest,
) -> dict[str, Any]:
    extension_names = [extension.name for extension in manifest.extensions]
    if not extension_names:
        return runtime_metadata or {}
    return _set_managed_resource(
        runtime_metadata, key="extensions", value=extension_names
    )


def _set_managed_resource(
    runtime_metadata: dict[str, Any] | None,
    *,
    key: str,
    value: Any,
) -> dict[str, Any]:
    merged = {} if runtime_metadata is None else deepcopy(runtime_metadata)

    raw_agent_host = merged.get("agent_host")
    if isinstance(raw_agent_host, dict):
        agent_host = raw_agent_host
    else:
        agent_host = {}
        merged["agent_host"] = agent_host

    raw_managed_resources = agent_host.get("managed_resources")
    if isinstance(raw_managed_resources, dict):
        managed_resources = raw_managed_resources
    else:
        managed_resources = {}
        agent_host["managed_resources"] = managed_resources

    managed_resources[key] = value
    return merged


def _merge_manifest_tool_profile(
    runtime_metadata: dict[str, Any] | None,
    *,
    manifest: AgentManifest,
) -> dict[str, Any]:
    merged = {} if runtime_metadata is None else deepcopy(runtime_metadata)

    selected: list[str] = []
    seen: set[str] = set()
    for index, tool in enumerate(manifest.built_in_tools):
        name = tool.name.strip()
        if name not in SUPPORTED_MANAGED_BUILTIN_TOOLS:
            supported = ", ".join(sorted(SUPPORTED_MANAGED_BUILTIN_TOOLS))
            raise ManifestValidationError(
                f"built_in_tools[{index}]: unknown built-in tool {tool.name!r}; "
                f"expected one of {supported}."
            )
        if name in seen:
            continue
        seen.add(name)
        selected.append(name)

    raw_agent_host = merged.get("agent_host")
    if isinstance(raw_agent_host, dict):
        agent_host = raw_agent_host
    else:
        agent_host = {}
        merged["agent_host"] = agent_host

    raw_managed_resources = agent_host.get("managed_resources")
    if isinstance(raw_managed_resources, dict):
        managed_resources = raw_managed_resources
    else:
        managed_resources = {}
        agent_host["managed_resources"] = managed_resources

    managed_resources["tool_profile"] = {"builtin_tools": selected}
    return merged


def _finalize_runtime_metadata(
    runtime_metadata: dict[str, Any] | None,
    *,
    manifest: AgentManifest,
    system_prompt: str,
    agents_md: str | None,
    prepared_runtime: PreparedRuntimeBuildResult | None,
) -> dict[str, Any]:
    merged = _merge_manifest_system_prompt(
        runtime_metadata,
        system_prompt=system_prompt,
    )
    merged = _merge_manifest_tool_profile(merged, manifest=manifest)
    merged = _merge_manifest_extensions(merged, manifest=manifest)
    if agents_md is not None:
        merged = _merge_manifest_agents_md(merged, agents_md=agents_md)
    if prepared_runtime is None:
        raise RuntimeError(
            "Manifest sandbox publish requires a prepared runtime build result."
        )
    return merge_manifest_sandbox_prepared_runtime_metadata(
        merged,
        prepared_runtime=prepared_runtime,
    )
