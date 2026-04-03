from __future__ import annotations

import io
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

from agent_host.domain import SourceSnapshotOrigin
from agent_host.execution import (
    build_source_snapshot_archive,
    collect_source_snapshot_audit_metadata,
    detect_source_snapshot_origin,
    extract_source_snapshot_archive,
)


def _git_available() -> bool:
    return shutil.which("git") is not None


@pytest.mark.skipif(not _git_available(), reason="git is required for this test")
def test_build_source_snapshot_archive_is_deterministic_and_git_aware(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init"], cwd=repo, check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"], cwd=repo, check=True
    )
    subprocess.run(
        ["git", "config", "user.name", "Test User"], cwd=repo, check=True
    )
    (repo / ".gitignore").write_text("node_modules/\n", encoding="utf-8")
    (repo / "dari.yml").write_text("name: support-agent\n", encoding="utf-8")
    (repo / "agent.py").write_text("print('hello')\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "initial"], cwd=repo, check=True)
    (repo / "notes.txt").write_text("deploy me\n", encoding="utf-8")
    (repo / "node_modules").mkdir()
    (repo / "node_modules" / "ignored.js").write_text(
        "console.log('ignored')\n", encoding="utf-8"
    )

    first_archive = build_source_snapshot_archive(
        repo,
        tmp_path / "first.tar.gz",
        environ={"CI": "false"},
    )
    second_archive = build_source_snapshot_archive(
        repo,
        tmp_path / "second.tar.gz",
        environ={"CI": "false"},
    )
    audit_metadata = collect_source_snapshot_audit_metadata(repo)

    assert first_archive.archive_sha256 == second_archive.archive_sha256
    assert first_archive.included_paths == (
        ".gitignore",
        "agent.py",
        "dari.yml",
        "notes.txt",
    )
    assert first_archive.origin is SourceSnapshotOrigin.LOCAL_CLI
    assert audit_metadata.git_commit_sha is not None
    assert audit_metadata.git_dirty is True

    with tarfile.open(first_archive.archive_path, mode="r:gz") as archive:
        assert archive.getnames() == [
            ".gitignore",
            "agent.py",
            "dari.yml",
            "notes.txt",
        ]


def test_build_source_snapshot_archive_rejects_symlinks(tmp_path: Path) -> None:
    source_root = tmp_path / "repo"
    source_root.mkdir()
    (source_root / "dari.yml").write_text("name: support-agent\n", encoding="utf-8")
    (source_root / "agent.py").write_text("print('hello')\n", encoding="utf-8")
    (source_root / "linked.py").symlink_to(source_root / "agent.py")

    with pytest.raises(ValueError, match="symlink"):
        build_source_snapshot_archive(source_root, tmp_path / "snapshot.tar.gz")


def test_extract_source_snapshot_archive_rejects_traversal_paths(
    tmp_path: Path,
) -> None:
    archive_path = tmp_path / "malicious.tar.gz"
    with tarfile.open(archive_path, mode="w:gz") as archive:
        payload = io.BytesIO(b"nope")
        info = tarfile.TarInfo("../escape.txt")
        info.size = 4
        archive.addfile(info, payload)

    with pytest.raises(ValueError, match="Invalid archive member path"):
        extract_source_snapshot_archive(archive_path, tmp_path / "out")


def test_extract_source_snapshot_archive_writes_safe_members(tmp_path: Path) -> None:
    source_root = tmp_path / "repo"
    source_root.mkdir()
    (source_root / "dari.yml").write_text("name: support-agent\n", encoding="utf-8")
    (source_root / "bin").mkdir()
    script_path = source_root / "bin" / "run.sh"
    script_path.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    script_path.chmod(0o755)

    built = build_source_snapshot_archive(source_root, tmp_path / "snapshot.tar.gz")
    extract_source_snapshot_archive(built.archive_path, tmp_path / "out")

    extracted_script = tmp_path / "out" / "bin" / "run.sh"
    assert extracted_script.read_text(encoding="utf-8") == "#!/bin/sh\necho ok\n"
    assert extracted_script.stat().st_mode & 0o777 == 0o755


def test_detect_source_snapshot_origin_prefers_ci_when_environment_marks_it() -> None:
    assert detect_source_snapshot_origin({"CI": "true"}) is SourceSnapshotOrigin.CI
    assert (
        detect_source_snapshot_origin({"GITHUB_ACTIONS": "true"})
        is SourceSnapshotOrigin.CI
    )
    assert (
        detect_source_snapshot_origin({"CI": "false"})
        is SourceSnapshotOrigin.LOCAL_CLI
    )
