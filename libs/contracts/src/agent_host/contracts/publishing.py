"""Contracts for agent publish flows."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class CreateAgentRequest:
    """Create an agent and its first version."""

    name: str
    source_snapshot_id: str
    manifest: dict[str, Any]
    runtime_metadata: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class CreateAgentResponse:
    """Agent create response payload."""

    agent_id: str
    version_id: str
    agent_url: str
    active_version_id: str


@dataclass(frozen=True, slots=True)
class PublishAgentVersionRequest:
    """Publish a new immutable version for an existing agent."""

    agent_id: str
    source_snapshot_id: str
    manifest: dict[str, Any] | None = None
    runtime_metadata: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class PublishAgentVersionResponse:
    """Publish-version response payload."""

    agent_id: str
    version_id: str
    agent_url: str
