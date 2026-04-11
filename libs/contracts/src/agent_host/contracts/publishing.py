"""Contracts for agent publish flows."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from agent_host.domain import SourceSnapshotAuditMetadata, SourceSnapshotOrigin
from .manifest import AgentManifest


@dataclass(frozen=True, slots=True)
class CreateAgentRequest:
    """Create an agent and its first version."""

    name: str
    source_snapshot_id: str
    manifest: AgentManifest
    runtime_metadata: dict[str, Any] | None = None
    execution_backend_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.manifest, AgentManifest):
            raise TypeError("manifest must be an AgentManifest.")


@dataclass(frozen=True, slots=True)
class InlineSourceBundle:
    """Inline source bundle payload already decoded from transport."""

    archive_bytes: bytes
    archive_sha256: str
    size_bytes: int
    origin: SourceSnapshotOrigin = SourceSnapshotOrigin.LOCAL_CLI
    audit_metadata: SourceSnapshotAuditMetadata = field(
        default_factory=SourceSnapshotAuditMetadata
    )
    metadata: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class CreateInlineAgentRequest:
    """Create an agent from an inline source bundle."""

    name: str
    manifest: AgentManifest
    source: InlineSourceBundle
    runtime_metadata: dict[str, Any] | None = None
    execution_backend_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.manifest, AgentManifest):
            raise TypeError("manifest must be an AgentManifest.")


@dataclass(frozen=True, slots=True)
class CreateAgentResponse:
    """Result returned after creating an agent."""

    agent_id: str
    version_id: str
    active_version_id: str


@dataclass(frozen=True, slots=True)
class PublishAgentVersionRequest:
    """Publish a new immutable version for an existing agent."""

    agent_id: str
    source_snapshot_id: str
    manifest: AgentManifest | None = None
    runtime_metadata: dict[str, Any] | None = None
    execution_backend_id: str | None = None

    def __post_init__(self) -> None:
        if self.manifest is not None and not isinstance(self.manifest, AgentManifest):
            raise TypeError("manifest must be an AgentManifest.")


@dataclass(frozen=True, slots=True)
class PublishInlineAgentVersionRequest:
    """Publish a new version from an inline source bundle."""

    agent_id: str
    source: InlineSourceBundle
    manifest: AgentManifest | None = None
    runtime_metadata: dict[str, Any] | None = None
    execution_backend_id: str | None = None

    def __post_init__(self) -> None:
        if self.manifest is not None and not isinstance(self.manifest, AgentManifest):
            raise TypeError("manifest must be an AgentManifest.")


@dataclass(frozen=True, slots=True)
class PublishAgentVersionResponse:
    """Result returned after publishing a new version."""

    agent_id: str
    version_id: str
