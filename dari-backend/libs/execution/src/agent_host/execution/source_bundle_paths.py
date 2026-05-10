"""Shared sandbox paths used by managed bundle-backed resources."""

from __future__ import annotations

from pathlib import PurePosixPath

MANAGED_SOURCE_BUNDLE_ROOT = (
    PurePosixPath(".dari") / "agent-resources" / "source-bundle"
)
MANAGED_EXTENSIONS_ROOT = PurePosixPath(".dari") / "agent-resources" / "extensions"


def build_managed_source_bundle_root(workspace_root: str) -> str:
    return str(PurePosixPath(workspace_root).joinpath(MANAGED_SOURCE_BUNDLE_ROOT))


def build_managed_extensions_root(workspace_root: str) -> str:
    return str(PurePosixPath(workspace_root).joinpath(MANAGED_EXTENSIONS_ROOT))
