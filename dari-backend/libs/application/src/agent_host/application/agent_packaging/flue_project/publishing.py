"""Flue project publish-time packaging path."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from agent_host.contracts import (
    AGENT_HOST_METADATA_KEY,
    AgentManifest,
    read_model_backend,
)


def finalize_flue_runtime_metadata(
    runtime_metadata: dict[str, Any] | None,
    *,
    manifest: AgentManifest,
) -> dict[str, Any]:
    """Return server-owned runtime metadata for the Flue worker path."""
    merged: dict[str, Any] = (
        {} if runtime_metadata is None else deepcopy(runtime_metadata)
    )
    raw_agent_host = merged.get(AGENT_HOST_METADATA_KEY)
    if isinstance(raw_agent_host, dict):
        agent_host = raw_agent_host
    else:
        agent_host = {}
        merged[AGENT_HOST_METADATA_KEY] = agent_host
    agent_host["flue_runtime"] = _flue_runtime_metadata(manifest, merged)
    return merged


def _flue_runtime_metadata(
    manifest: AgentManifest,
    runtime_metadata: dict[str, Any],
) -> dict[str, str]:
    payload: dict[str, str] = {}
    manifest_flue = None if manifest.harness is None else manifest.harness.flue
    agent = None if manifest_flue is None else manifest_flue.agent
    if agent is None and isinstance(manifest.name, str) and manifest.name.strip():
        agent = manifest.name.strip()
    if agent is not None:
        payload["agent"] = agent
    if manifest_flue is not None and manifest_flue.build_command is not None:
        payload["build_command"] = manifest_flue.build_command

    backend = read_model_backend(runtime_metadata)
    if backend.kind == "router" and backend.router_id is not None:
        payload["routing_router_id"] = backend.router_id
    return payload
