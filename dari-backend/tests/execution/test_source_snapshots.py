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
from agent_host.execution.storage import source_snapshots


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
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=repo, check=True)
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


def test_extract_source_snapshot_archive_creates_directories(tmp_path: Path) -> None:
    archive_path = tmp_path / "dirs.tar.gz"
    with tarfile.open(archive_path, mode="w:gz") as archive:
        info = tarfile.TarInfo("nested")
        info.type = tarfile.DIRTYPE
        archive.addfile(info)

    extract_source_snapshot_archive(archive_path, tmp_path / "out")

    extracted_dir = tmp_path / "out" / "nested"
    assert extracted_dir.is_dir()
    assert extracted_dir.stat().st_mode & 0o777 == 0o755


def test_detect_source_snapshot_origin_prefers_ci_when_environment_marks_it() -> None:
    assert detect_source_snapshot_origin({"CI": "true"}) is SourceSnapshotOrigin.CI
    assert (
        detect_source_snapshot_origin({"GITHUB_ACTIONS": "true"})
        is SourceSnapshotOrigin.CI
    )
    assert (
        detect_source_snapshot_origin({"CI": "false"}) is SourceSnapshotOrigin.LOCAL_CLI
    )


def test_build_source_snapshot_archive_validates_root_destination_and_manifest(
    tmp_path: Path,
) -> None:
    missing = tmp_path / "missing"
    with pytest.raises(FileNotFoundError):
        build_source_snapshot_archive(missing, tmp_path / "snapshot.tar.gz")

    not_dir = tmp_path / "file.txt"
    not_dir.write_text("x", encoding="utf-8")
    with pytest.raises(NotADirectoryError):
        build_source_snapshot_archive(not_dir, tmp_path / "snapshot.tar.gz")

    source_root = tmp_path / "repo"
    source_root.mkdir()
    (source_root / "agent.py").write_text("print('hello')\n", encoding="utf-8")
    with pytest.raises(ValueError, match="dari.yml"):
        build_source_snapshot_archive(source_root, tmp_path / "snapshot.tar.gz")

    (source_root / "dari.yml").write_text("name: support-agent\n", encoding="utf-8")
    with pytest.raises(ValueError, match="outside"):
        build_source_snapshot_archive(source_root, source_root / "snapshot.tar.gz")


def test_fallback_snapshot_selection_excludes_local_noise(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source_root = tmp_path / "repo"
    source_root.mkdir()
    (source_root / "dari.yml").write_text("name: support-agent\n", encoding="utf-8")
    (source_root / ".DS_Store").write_text("skip", encoding="utf-8")
    (source_root / "__pycache__").mkdir()
    (source_root / "__pycache__" / "agent.pyc").write_text("skip", encoding="utf-8")

    monkeypatch.setattr(source_snapshots, "_git_snapshot_paths", lambda root: None)
    built = build_source_snapshot_archive(source_root, tmp_path / "snapshot.tar.gz")

    assert built.included_paths == ("dari.yml",)


def test_extract_source_snapshot_archive_skips_links_and_rejects_special_members(
    tmp_path: Path,
) -> None:
    link_archive_path = tmp_path / "link.tar.gz"
    with tarfile.open(link_archive_path, mode="w:gz") as archive:
        info = tarfile.TarInfo("node_modules/.bin/runtime-dep")
        info.type = tarfile.SYMTYPE
        info.linkname = "../runtime-dep/index.js"
        archive.addfile(info)

    out_dir = tmp_path / "out-link"
    extract_source_snapshot_archive(link_archive_path, out_dir)
    assert not (out_dir / "node_modules" / ".bin" / "runtime-dep").exists()

    fifo_archive_path = tmp_path / "fifo.tar.gz"
    with tarfile.open(fifo_archive_path, mode="w:gz") as archive:
        info = tarfile.TarInfo("fifo")
        info.type = tarfile.FIFOTYPE
        archive.addfile(info)

    with pytest.raises(ValueError, match="regular file"):
        extract_source_snapshot_archive(fifo_archive_path, tmp_path / "out-fifo")


def test_extract_source_snapshot_archive_rejects_members_without_payload(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive_path = tmp_path / "snapshot.tar.gz"
    with tarfile.open(archive_path, mode="w:gz") as archive:
        info = tarfile.TarInfo("file.txt")
        info.size = 1
        archive.addfile(info, io.BytesIO(b"x"))

    original_open = tarfile.open

    class BrokenArchive:
        def __enter__(self):
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def getmembers(self):
            info = tarfile.TarInfo("file.txt")
            info.size = 1
            return [info]

        def extractfile(self, member: object) -> None:
            return None

    def fake_open(*args: object, **kwargs: object) -> object:
        if args and args[0] == archive_path.resolve():
            return BrokenArchive()
        return original_open(*args, **kwargs)

    monkeypatch.setattr(tarfile, "open", fake_open)

    with pytest.raises(ValueError, match="no file payload"):
        extract_source_snapshot_archive(archive_path, tmp_path / "out")


def test_git_helpers_handle_failures_and_binary_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/git")

    def failed_run(*args: object, **kwargs: object) -> object:
        return subprocess.CompletedProcess(
            args=["git"],
            returncode=1,
            stdout=b"" if kwargs.get("text") is False else "",
            stderr=b"boom" if kwargs.get("text") is False else "boom",
        )

    monkeypatch.setattr(subprocess, "run", failed_run)
    assert source_snapshots._run_git(tmp_path, ["status"], check=False) is None
    with pytest.raises(RuntimeError, match="boom"):
        source_snapshots._run_git(tmp_path, ["status"], check=True, text=False)

    def ok_run(*args: object, **kwargs: object) -> object:
        return subprocess.CompletedProcess(
            args=["git"],
            returncode=0,
            stdout=b"a\x00b\x00" if kwargs.get("text") is False else " text\n",
            stderr=b"" if kwargs.get("text") is False else "",
        )

    monkeypatch.setattr(subprocess, "run", ok_run)
    assert source_snapshots._run_git(tmp_path, ["ls-files"], check=True) == "text"
    assert (
        source_snapshots._run_git(
            tmp_path,
            ["ls-files", "-z"],
            check=True,
            text=False,
        )
        == b"a\x00b\x00"
    )

    monkeypatch.setattr(shutil, "which", lambda name: None)
    assert source_snapshots._run_git(tmp_path, ["status"], check=False) is None


def test_git_snapshot_paths_for_subdirectory_and_invalid_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = tmp_path / "repo"
    deploy_root = repo / "agents" / "support"
    deploy_root.mkdir(parents=True)
    (deploy_root / "dari.yml").write_text("name: support\n", encoding="utf-8")
    (deploy_root / "tool.py").write_text("print('hi')\n", encoding="utf-8")
    (repo / "outside.py").write_text("print('outside')\n", encoding="utf-8")

    calls: list[tuple[Path, tuple[str, ...], bool]] = []

    def fake_run_git(cwd: Path, args, *, check: bool, text: bool = True):
        calls.append((cwd, tuple(args), text))
        if args[:2] == ["rev-parse", "--show-toplevel"]:
            return str(repo)
        if args[:1] == ["ls-files"]:
            return (
                b"agents/support/dari.yml\x00outside.py\x00agents/support/tool.py\x00"
            )
        raise AssertionError(args)

    monkeypatch.setattr(source_snapshots, "_run_git", fake_run_git)

    assert source_snapshots._git_snapshot_paths(deploy_root) == [
        "dari.yml",
        "tool.py",
    ]
    assert calls[-1][2] is False

    with pytest.raises(ValueError, match="Invalid snapshot path"):
        source_snapshots._ensure_allowed_snapshot_path(
            deploy_root / "dari.yml",
            Path("../escape"),
        )
    with pytest.raises(ValueError, match="regular files"):
        source_snapshots._ensure_allowed_snapshot_path(deploy_root, Path("nested"))


def test_collect_git_metadata_handles_missing_git_values(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()

    def fake_run_git(cwd: Path, args, *, check: bool, text: bool = True):
        del cwd, check, text
        if args[:2] == ["rev-parse", "--show-toplevel"]:
            return str(repo)
        if args[:2] == ["rev-parse", "HEAD"]:
            return None
        if args[:1] == ["symbolic-ref"]:
            return None
        if args[:1] == ["status"]:
            return b"dirty"
        raise AssertionError(args)

    monkeypatch.setattr(source_snapshots, "_run_git", fake_run_git)

    metadata = source_snapshots._collect_git_metadata(repo)

    assert metadata is not None
    assert metadata.git_commit_sha is None
    assert metadata.git_ref is None
    assert metadata.git_dirty is True


def test_audit_metadata_collects_github_actions_url(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        source_snapshots,
        "_collect_git_metadata",
        lambda root: source_snapshots.SourceSnapshotAuditMetadata(
            git_commit_sha="abc",
            git_ref="main",
            git_dirty=False,
        ),
    )

    metadata = collect_source_snapshot_audit_metadata(
        tmp_path,
        environ={
            "GITHUB_ACTIONS": "true",
            "GITHUB_RUN_ID": "42",
            "GITHUB_SERVER_URL": "https://github.com/",
            "GITHUB_REPOSITORY": "mupt-ai/dari",
        },
    )

    assert metadata.ci_provider == "github_actions"
    assert metadata.ci_run_url == "https://github.com/mupt-ai/dari/actions/runs/42"
