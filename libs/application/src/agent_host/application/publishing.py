"""Application services for agent publish flows."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import (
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

from .errors import (
    AgentAccessError,
    AgentNotFoundError,
    ManifestValidationError,
    SourceSnapshotAccessError,
    SourceSnapshotNotFoundError,
    SourceSnapshotNotReadyError,
)
from .credentials import normalize_environment_variable_name


class AgentPublishingService:
    """Create agents and publish immutable versions from ready snapshots."""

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
        manifest = _validate_and_normalize_manifest(request.manifest)

        agent = Agent(
            id=generate_prefixed_id("agt"),
            name=request.name,
            organization_id=principal_id,
        )
        version = Version(
            id=generate_prefixed_id("ver"),
            agent=agent,
            source_snapshot=snapshot,
            manifest_json=manifest,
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
        prior_manifest, prior_runtime_metadata = await self._get_active_version_data(
            session, agent
        )
        manifest = (
            _validate_and_normalize_manifest(request.manifest)
            if request.manifest is not None
            else prior_manifest
        )
        version = Version(
            id=generate_prefixed_id("ver"),
            agent=agent,
            source_snapshot=snapshot,
            manifest_json=manifest,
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
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        if agent.active_version_id is None:
            raise RuntimeError(f"Agent {agent.id!r} does not have an active version.")

        version = await get_version(session, version_id=agent.active_version_id)
        if version is None:
            raise RuntimeError(
                f"Active version {agent.active_version_id!r} for agent "
                f"{agent.id!r} was not found."
            )
        return version.manifest_json, version.runtime_metadata_json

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


def _validate_and_normalize_manifest(manifest: Mapping[str, Any]) -> dict[str, Any]:
    """Validate env/secrets fields and normalize env-var-safe identifiers."""
    normalized_manifest = dict(manifest)

    raw_env = manifest.get("env")
    if raw_env is not None:
        if not isinstance(raw_env, Mapping):
            raise ManifestValidationError(
                "Manifest env must be a mapping of string values."
            )
        normalized_env: dict[str, str] = {}
        for raw_name, raw_value in raw_env.items():
            if not isinstance(raw_name, str):
                raise ManifestValidationError("Manifest env keys must be strings.")
            name = _normalize_manifest_identifier(raw_name, label="env key")
            if not isinstance(raw_value, str):
                raise ManifestValidationError(
                    f"Manifest env value for {name!r} must be a string."
                )
            if name in normalized_env:
                raise ManifestValidationError(
                    f"Manifest env declares duplicate key {name!r}."
                )
            normalized_env[name] = raw_value
        normalized_manifest["env"] = normalized_env

    raw_secrets = manifest.get("secrets")
    normalized_secrets: list[str] = []
    if raw_secrets is not None:
        if not isinstance(raw_secrets, list):
            raise ManifestValidationError(
                "Manifest secrets must be a list of env-var-safe names."
            )
        seen_secret_names: set[str] = set()
        for raw_name in raw_secrets:
            name = _normalize_manifest_identifier(raw_name, label="secret name")
            if name in seen_secret_names:
                raise ManifestValidationError(
                    f"Manifest declares duplicate secret name {name!r}."
                )
            seen_secret_names.add(name)
            normalized_secrets.append(name)
        normalized_manifest["secrets"] = normalized_secrets

    overlap = sorted(set(normalized_manifest.get("env", {})) & set(normalized_secrets))
    if overlap:
        raise ManifestValidationError(
            "Manifest secret names must not overlap env keys: " + ", ".join(overlap)
        )
    return normalized_manifest


def _normalize_manifest_identifier(raw_name: Any, *, label: str) -> str:
    if not isinstance(raw_name, str):
        raise ManifestValidationError(f"Manifest {label}s must be strings.")
    try:
        return normalize_environment_variable_name(raw_name)
    except ValueError as exc:
        raise ManifestValidationError(
            f"Manifest {label} {raw_name!r} must match ^[A-Z_][A-Z0-9_]*$."
        ) from exc
