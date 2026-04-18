"""Shared sandbox paths used by managed bundle-backed resources."""

from __future__ import annotations

from pathlib import PurePosixPath

MANAGED_SOURCE_BUNDLE_ROOT = (
    PurePosixPath(".dari") / "agent-resources" / "source-bundle"
)


def build_managed_source_bundle_root(workspace_root: str) -> str:
    return str(PurePosixPath(workspace_root).joinpath(MANAGED_SOURCE_BUNDLE_ROOT))
