"""Transport-to-contract translation helpers for agent routes."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from agent_host.contracts import AgentManifest


def build_agent_manifest(manifest: dict[str, Any]) -> AgentManifest:
    """Translate raw manifest transport data into the shared manifest contract."""
    try:
        return AgentManifest.from_mapping(manifest)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def resolve_agent_name(explicit_name: str | None, manifest: AgentManifest) -> str:
    """Resolve the effective agent name from the request payload."""
    manifest_name = manifest.name
    if explicit_name and manifest_name and explicit_name != manifest_name:
        raise HTTPException(
            status_code=400,
            detail="Request name did not match manifest.name",
        )
    if explicit_name:
        return explicit_name
    if manifest_name:
        return manifest_name
    raise HTTPException(status_code=400, detail="Agent name is required")
