from __future__ import annotations

import pytest

from agent_host.application.workspace_archives import normalize_workspace_archive_paths
from agent_host.application import WorkspaceArchivePathError


def test_normalize_workspace_archive_paths_accepts_full_workspace_aliases() -> None:
    assert normalize_workspace_archive_paths(["", ".", "/workspace/", "reports"]) == [
        ""
    ]


def test_normalize_workspace_archive_paths_accepts_workspace_relative_paths() -> None:
    assert normalize_workspace_archive_paths(
        ["reports", "/workspace/logs", "reports"]
    ) == [
        "reports",
        "logs",
    ]


def test_normalize_workspace_archive_paths_rejects_escape() -> None:
    with pytest.raises(WorkspaceArchivePathError):
        normalize_workspace_archive_paths(["../secret"])
