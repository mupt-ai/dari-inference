"""Application services for agent publish flows."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from io import BytesIO
import logging
from shutil import copyfileobj
from pathlib import Path, PurePosixPath
import posixpath
import tarfile
from tempfile import TemporaryDirectory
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
    generate_prefixed_id,
)
from agent_host.execution.storage.object_store import (
    SourceSnapshotObjectStore,
)
from agent_host.observability import capture_async as capture_event

from agent_host.contracts.helpers.datetimes import normalize_utc
from .bundle_inspection import LoadedBundle, load_bundle_details_from_archive_path
from .source_snapshot_integrity import (
    SourceSnapshotIntegrityError,
    copy_verified_source_snapshot_archive_to_path,
    read_verified_source_snapshot_archive,
)
from .errors import (
    AgentAccessError,
    AgentNameAmbiguousError,
    AgentNotFoundError,
    ManifestValidationError,
    OrganizationCredentialNotFoundError,
    SourceSnapshotAccessError,
    SourceSnapshotInUseError,
    SourceSnapshotNotFoundError,
    SourceSnapshotNotReadyError,
)

logger = logging.getLogger(__name__)

# Leased window during which a snapshot is protected from concurrent deletes
# while a publish validates and commits a version; self-heals if a publish
# process dies.
PUBLISH_LEASE_DURATION = timedelta(minutes=15)
MAX_BUNDLE_FILE_VIEW_BYTES = 1024 * 1024
RUNTIME_ARCHIVE_SOURCE_SIDECAR_PATH = ".dari-source.tar.gz"
_RUNTIME_ARCHIVE_MARKER_PATH = ".dari-built"
_RUNTIME_ARCHIVE_HIDDEN_PATHS = frozenset(
    {
        RUNTIME_ARCHIVE_SOURCE_SIDECAR_PATH,
        _RUNTIME_ARCHIVE_MARKER_PATH,
        "db.ts",
        "dist",
        "node_modules",
    }
)
_RUNTIME_ARCHIVE_HIDDEN_PREFIXES = ("dist/", "node_modules/")
_RUNTIME_SIDECAR_SCAN_MEMBER_LIMIT = 128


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
        max_source_snapshot_archive_size_bytes: int = DEFAULT_MAX_SOURCE_SNAPSHOT_ARCHIVE_SIZE_BYTES,
    ) -> None:
        if max_source_snapshot_archive_size_bytes <= 0:
            raise ValueError("max_source_snapshot_archive_size_bytes must be positive.")
        self._object_store = object_store
        self._organization_credential_resolver = organization_credential_resolver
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
            manifest = validated_bundle.bundle.manifest
            agent_name = _resolve_agent_name(request.name, manifest)
            matching_agents = await self._locked_agents_by_name(
                session,
                organization_id=principal_id,
                name=agent_name,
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
            return await self._publish_to_existing_agent(
                session,
                agent_id=matching_agents[0].id,
                request=request,
                principal_id=principal_id,
                api_key_id=api_key_id,
                user_id=user_id,
            )

        try:
            await self._acquire_publish_lease(session, snapshot.id)
            requested_runtime_metadata = _resolve_requested_runtime_metadata(
                None,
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
            # _acquire_publish_lease commits so the lease is visible to concurrent
            # snapshot deletes. That commit releases transaction-scoped advisory
            # locks, so reacquire the org/name lock for the rest of the create
            # decision and re-check before we persist a new agent.
            matching_agents = await self._locked_agents_by_name(
                session,
                organization_id=principal_id,
                name=agent_name,
            )
            if matching_agents:
                matching_agent_id = matching_agents[0].id
                await session.rollback()
                return await self._publish_to_existing_agent(
                    session,
                    agent_id=matching_agent_id,
                    request=request,
                    principal_id=principal_id,
                    api_key_id=api_key_id,
                    user_id=user_id,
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
        version_id = await self._build_and_persist_version(
            session,
            event_user_id=event_user_id,
            principal_id=principal_id,
            api_key_id=api_key_id,
            agent_id=agent_id,
            new_agent_name=agent_name,
            version_id=generate_prefixed_id("ver"),
            snapshot_id=snapshot.id,
            state_object_key=snapshot.object_key,
            source_metadata=self._build_source_metadata(snapshot),
            validated_bundle=validated_bundle,
            requested_runtime_metadata=requested_runtime_metadata,
        )
        return CreateAgentResponse(
            agent_id=agent_id,
            version_id=version_id,
            active_version_id=version_id,
        )

    async def _publish_to_existing_agent(
        self,
        session: AsyncSession,
        *,
        agent_id: str,
        request: CreateAgentRequest,
        principal_id: str,
        api_key_id: str | None,
        user_id: str | None,
    ) -> CreateAgentResponse:
        """Route a deploy-by-name request to the existing agent with that name."""
        published = await self.publish_agent_version(
            session,
            PublishAgentVersionRequest(
                agent_id=agent_id,
                source_snapshot_id=request.source_snapshot_id,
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

    async def publish_agent_version(
        self,
        session: AsyncSession,
        request: PublishAgentVersionRequest,
        *,
        principal_id: str,
        api_key_id: str | None = None,
        user_id: str | None = None,
        runtime_metadata: dict[str, Any] | None = None,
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
            manifest = validated_bundle.bundle.manifest
            prior_runtime_metadata: dict[str, Any] | None = None
            if agent.active_version_id is not None:
                _, prior_runtime_metadata = await self._get_active_version_data(
                    session, agent
                )
            requested_runtime_metadata = _resolve_requested_runtime_metadata(
                runtime_metadata,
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
        agent_id = agent.id
        version_id = await self._build_and_persist_version(
            session,
            event_user_id=event_user_id,
            principal_id=principal_id,
            api_key_id=api_key_id,
            agent_id=agent_id,
            new_agent_name=None,
            version_id=generate_prefixed_id("ver"),
            snapshot_id=snapshot.id,
            state_object_key=snapshot.object_key,
            source_metadata=self._build_source_metadata(snapshot),
            validated_bundle=validated_bundle,
            requested_runtime_metadata=requested_runtime_metadata,
        )
        return PublishAgentVersionResponse(
            agent_id=agent_id,
            version_id=version_id,
        )

    async def _build_and_persist_version(
        self,
        session: AsyncSession,
        *,
        event_user_id: str,
        principal_id: str,
        api_key_id: str | None,
        agent_id: str,
        new_agent_name: str | None,
        version_id: str,
        snapshot_id: str,
        state_object_key: str,
        source_metadata: dict[str, Any],
        validated_bundle: _ValidatedSnapshotBundle,
        requested_runtime_metadata: dict[str, Any] | None,
    ) -> str:
        """Persist a new Flue version and make it active.

        Shared tail of ``create_agent`` and ``publish_agent_version``. When
        ``new_agent_name`` is set a new agent row is created alongside the
        version. On failure this rolls back, releases the publish lease, and
        emits ``publish.failed``.
        """
        bundle = validated_bundle.bundle
        manifest = bundle.manifest
        is_new_agent = new_agent_name is not None
        event_agent_id = None if is_new_agent else agent_id
        try:
            runtime_metadata = _finalize_runtime_metadata(
                requested_runtime_metadata,
                manifest=manifest,
            )
            finalized_properties: dict[str, Any] = {
                "is_new_agent": is_new_agent,
                "sandbox_provider": _manifest_sandbox_provider(manifest),
            }
            if event_agent_id is not None:
                finalized_properties["agent_id"] = event_agent_id
            await capture_event(
                "publish.runtime_metadata_finalized",
                distinct_id=event_user_id,
                organization_id=principal_id,
                properties=finalized_properties,
            )
            if new_agent_name is not None:
                agent = Agent(
                    id=agent_id,
                    name=new_agent_name,
                    organization_id=principal_id,
                )
                session.add(agent)
            else:
                persisted_agent = await session.get(Agent, agent_id)
                if persisted_agent is None:
                    raise RuntimeError(
                        f"Agent {agent_id!r} disappeared before publish commit."
                    )
                agent = persisted_agent
            version = Version(
                id=version_id,
                agent=agent,
                source_snapshot_id=snapshot_id,
                manifest_json=manifest.to_dict(),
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
            agent.active_version_id = version.id
            await session.commit()
        except Exception as exc:
            await session.rollback()
            await self._release_publish_lease(session, snapshot_id)
            failed_properties: dict[str, Any] = {
                "stage": "commit",
                "is_new_agent": is_new_agent,
                "error_type": type(exc).__name__,
            }
            if event_agent_id is not None:
                failed_properties["agent_id"] = event_agent_id
            await capture_event(
                "publish.failed",
                distinct_id=event_user_id,
                organization_id=principal_id,
                properties=failed_properties,
            )
            raise

        await capture_event(
            "publish.completed",
            distinct_id=event_user_id,
            organization_id=principal_id,
            properties={
                "is_new_agent": is_new_agent,
                "agent_id": agent_id,
                "version_id": version.id,
            },
        )
        return version.id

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

    async def _locked_agents_by_name(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
        name: str,
    ) -> list[Agent]:
        """Lock the org/name decision and list existing agents with that name."""
        await self._lock_agent_name_lookup(
            session,
            organization_id=organization_id,
            name_normalized=name,
        )
        matching_agents = await list_agents_by_normalized_name_for_organization(
            session,
            organization_id=organization_id,
            name_normalized=name,
        )
        if len(matching_agents) > 1:
            raise AgentNameAmbiguousError(
                name=name,
                agents=[
                    {
                        "id": agent.id,
                        "name": agent.name,
                        "created_at": agent.created_at.isoformat(),
                    }
                    for agent in matching_agents
                ],
            )
        return matching_agents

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
            manifest=_public_manifest_payload(version.manifest_json),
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
        runtime_metadata = write_model_backend(None, backend, include_direct=True)
        published = await self.publish_agent_version(
            session,
            PublishAgentVersionRequest(
                agent_id=agent.id,
                source_snapshot_id=active_version.source_snapshot_id,
            ),
            principal_id=principal_id,
            api_key_id=api_key_id,
            user_id=user_id,
            runtime_metadata=runtime_metadata,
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
        with TemporaryDirectory(prefix="agent-host-version-bundle-") as temp_dir:
            archive_path = Path(temp_dir) / "bundle.tar.gz"
            await self._copy_version_archive_to_path(session, version, archive_path)
            members = _load_visible_bundle_members_from_archive_path(archive_path)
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
        with TemporaryDirectory(prefix="agent-host-version-bundle-") as temp_dir:
            archive_path = Path(temp_dir) / "bundle.tar.gz"
            await self._copy_version_archive_to_path(session, version, archive_path)
            members = _load_visible_bundle_members_from_archive_path(
                archive_path,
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
        harness = getattr(manifest, "harness", None)
        if harness is None or harness.kind != "flue":
            raise ManifestValidationError(
                "Only Flue project manifests can be published."
            )

        names: list[str] = []
        if manifest.sandbox is not None:
            if manifest.sandbox.provider_api_key_secret is not None:
                names.append(manifest.sandbox.provider_api_key_secret)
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
            with TemporaryDirectory(prefix="agent-host-source-snapshot-") as temp_dir:
                archive_path = Path(temp_dir) / "source.tar.gz"
                await copy_verified_source_snapshot_archive_to_path(
                    self._object_store,
                    snapshot,
                    archive_path,
                    max_size_bytes=self._max_source_snapshot_archive_size_bytes,
                )
                bundle = load_bundle_details_from_archive_path(archive_path)
        except (FileNotFoundError, SourceSnapshotIntegrityError) as exc:
            raise SourceSnapshotNotReadyError(
                f"Snapshot {snapshot.id!r} failed integrity verification."
            ) from exc
        return _ValidatedSnapshotBundle(bundle=bundle)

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

    async def _copy_version_archive_to_path(
        self,
        session: AsyncSession,
        version: Version,
        destination_path: Path,
    ) -> None:
        if version.source_snapshot_id is None:
            raise RuntimeError(f"Version {version.id!r} is missing a source snapshot.")
        snapshot = await session.get(SourceSnapshot, version.source_snapshot_id)
        if snapshot is None:
            raise RuntimeError(
                f"Version {version.id!r} references missing source snapshot "
                f"{version.source_snapshot_id!r}."
            )
        try:
            await copy_verified_source_snapshot_archive_to_path(
                self._object_store,
                snapshot,
                destination_path,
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


def _public_manifest_payload(manifest_json: dict[str, Any]) -> dict[str, Any]:
    try:
        manifest = AgentManifest.from_stored_object(manifest_json)
    except ValueError:
        return deepcopy(manifest_json)
    return manifest.to_public_dict()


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
    if _is_flue_manifest(manifest):
        base_metadata = request_runtime_metadata
    else:
        base_metadata = (
            request_runtime_metadata
            if request_runtime_metadata is not None
            else prior_runtime_metadata
        )
    if _metadata_has_model_backend_selection(request_runtime_metadata):
        return request_runtime_metadata
    if _metadata_selects_direct_model(prior_runtime_metadata):
        prior_selection = read_model_backend(prior_runtime_metadata)
        return write_model_backend(base_metadata, prior_selection, include_direct=True)
    if manifest.model_backend is None:
        if _metadata_has_model_backend_selection(prior_runtime_metadata):
            prior_selection = read_model_backend(prior_runtime_metadata)
            return write_model_backend(
                base_metadata, prior_selection, include_direct=True
            )
        return base_metadata
    return write_model_backend(base_metadata, manifest.model_backend)


def _is_flue_manifest(manifest: AgentManifest) -> bool:
    return manifest.harness is not None and manifest.harness.kind == "flue"


def _metadata_has_model_backend_selection(
    runtime_metadata: dict[str, Any] | None,
) -> bool:
    if not isinstance(runtime_metadata, dict):
        return False
    agent_host = runtime_metadata.get(AGENT_HOST_METADATA_KEY)
    return isinstance(agent_host, dict) and MODEL_BACKEND_METADATA_KEY in agent_host


def _metadata_selects_direct_model(runtime_metadata: dict[str, Any] | None) -> bool:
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
    with tarfile.open(fileobj=BytesIO(archive_bytes), mode="r:gz") as archive:
        return _load_bundle_members_from_tar(archive, payload_path=payload_path)


def _load_visible_bundle_members_from_archive_path(
    archive_path: Path,
    *,
    payload_path: str | None = None,
) -> dict[str, _BundleMember]:
    with TemporaryDirectory(prefix="agent-host-visible-bundle-") as temp_dir:
        sidecar_path = Path(temp_dir) / "source.tar.gz"
        has_sidecar, is_runtime_archive = _extract_source_sidecar_archive_to_path(
            archive_path,
            sidecar_path,
        )
        visible_archive_path = sidecar_path if has_sidecar else archive_path
        with tarfile.open(visible_archive_path, mode="r:gz") as archive:
            return _load_bundle_members_from_tar(
                archive,
                payload_path=payload_path,
                hide_runtime_artifacts=is_runtime_archive and not has_sidecar,
            )


def _extract_source_sidecar_archive_to_path(
    archive_path: Path,
    destination_path: Path,
) -> tuple[bool, bool]:
    is_runtime_archive = False
    with tarfile.open(archive_path, mode="r:gz") as archive:
        for index, member in enumerate(archive):
            path = _normalize_archive_member_name(member.name)
            if path == _RUNTIME_ARCHIVE_MARKER_PATH:
                is_runtime_archive = True
            if path == RUNTIME_ARCHIVE_SOURCE_SIDECAR_PATH:
                if not member.isfile():
                    raise ValueError(
                        f"Archive member {member.name!r} must be a regular file."
                    )
                extracted = archive.extractfile(member)
                if extracted is None:
                    raise ValueError(
                        f"Archive member {member.name!r} had no file payload."
                    )
                destination_path.parent.mkdir(parents=True, exist_ok=True)
                with extracted, destination_path.open("wb") as output_file:
                    copyfileobj(extracted, output_file)
                return True, is_runtime_archive
            if index + 1 >= _RUNTIME_SIDECAR_SCAN_MEMBER_LIMIT:
                break
    return False, is_runtime_archive


def _load_bundle_members_from_tar(
    archive: tarfile.TarFile,
    *,
    payload_path: str | None = None,
    hide_runtime_artifacts: bool = False,
) -> dict[str, _BundleMember]:
    members: dict[str, _BundleMember] = {}
    for member in archive:
        if member.issym() or member.islnk():
            path = _normalize_archive_member_name(member.name)
            if hide_runtime_artifacts and _is_hidden_runtime_archive_path(path):
                continue
            _validate_archive_link_member(member)
            continue
        path = _normalize_archive_member_path(member)
        if hide_runtime_artifacts and _is_hidden_runtime_archive_path(path):
            continue
        if member.isdir():
            members[path] = _BundleMember(path=path, type="directory")
            continue
        payload = None
        if payload_path == path:
            extracted = archive.extractfile(member)
            if extracted is None:
                raise ValueError(f"Archive member {member.name!r} had no file payload.")
            with extracted:
                payload = extracted.read(MAX_BUNDLE_FILE_VIEW_BYTES + 1)
        members[path] = _BundleMember(
            path=path,
            type="file",
            size_bytes=member.size,
            payload=payload,
        )
    return members


def _is_hidden_runtime_archive_path(path: str) -> bool:
    return path in _RUNTIME_ARCHIVE_HIDDEN_PATHS or path.startswith(
        _RUNTIME_ARCHIVE_HIDDEN_PREFIXES
    )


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
    path = _normalize_archive_member_name(member.name)
    if member.issym() or member.islnk():
        raise ValueError(f"Archive member {member.name!r} cannot be a link.")
    if not (member.isfile() or member.isdir()):
        raise ValueError(
            f"Archive member {member.name!r} must be a regular file or directory."
        )
    return path


def _normalize_archive_member_name(name: str) -> str:
    normalized = PurePosixPath(name)
    if normalized.is_absolute() or ".." in normalized.parts:
        raise ValueError(f"Invalid archive member path {name!r}.")
    path = normalized.as_posix().rstrip("/")
    if not path or path == ".":
        raise ValueError(f"Invalid archive member path {name!r}.")
    return path


def _validate_archive_link_member(member: tarfile.TarInfo) -> None:
    path = _normalize_archive_member_name(member.name)
    link_target = PurePosixPath(member.linkname)
    if not member.linkname or link_target.is_absolute():
        raise ValueError(f"Archive link {member.name!r} points outside the project.")
    resolved = posixpath.normpath(
        posixpath.join(PurePosixPath(path).parent.as_posix(), member.linkname)
    )
    if resolved in {"", "."} or resolved == ".." or resolved.startswith("../"):
        raise ValueError(f"Archive link {member.name!r} points outside the project.")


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


def _finalize_runtime_metadata(
    runtime_metadata: dict[str, Any] | None,
    *,
    manifest: AgentManifest,
) -> dict[str, Any]:
    if manifest.harness is None or manifest.harness.kind != "flue":
        raise ManifestValidationError("Only Flue project manifests can be published.")

    from .agent_packaging.flue_project.publishing import (
        finalize_flue_runtime_metadata,
    )

    return finalize_flue_runtime_metadata(
        runtime_metadata,
        manifest=manifest,
    )
