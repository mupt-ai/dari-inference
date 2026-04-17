"""Shared sandbox paths used by managed custom tools."""

from __future__ import annotations

from pathlib import PurePosixPath

CUSTOM_TOOL_BUNDLE_ROOT = (
    PurePosixPath(".dari") / "agent-resources" / "custom-tool-bundle"
)


def build_custom_tool_bundle_root(workspace_root: str) -> str:
    return str(PurePosixPath(workspace_root).joinpath(CUSTOM_TOOL_BUNDLE_ROOT))
