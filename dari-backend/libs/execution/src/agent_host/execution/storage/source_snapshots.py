"""Build and unpack immutable source snapshot archives."""

from __future__ import annotations

import gzip
import hashlib
import os
import shutil
import stat
import subprocess
import tarfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Iterable, Mapping

from agent_host.domain import (
    SourceSnapshotAuditMetadata,
    SourceSnapshotOrigin,
)

CHUNK_SIZE = 64 * 1024
EXCLUDED_FALLBACK_DIRECTORY_NAMES = {
    ".dari",
    ".git",
    ".pytest_cache",
    ".venv",
    "__pycache__",
    "node_modules",
}
EXCLUDED_FALLBACK_FILE_NAMES = {".DS_Store"}


@dataclass(frozen=True, slots=True)
class BuiltSourceSnapshot:
    """Metadata describing a locally packaged source snapshot."""

    archive_path: Path
    archive_sha256: str
    size_bytes: int
    included_paths: tuple[str, ...]
    origin: SourceSnapshotOrigin
    audit_metadata: SourceSnapshotAuditMetadata


def build_source_snapshot_archive(
    deploy_root: Path,
    destination_path: Path,
    *,
    environ: Mapping[str, str] | None = None,
) -> BuiltSourceSnapshot:
    """Build a deterministic `.tar.gz` archive from a deploy root."""
    resolved_root = deploy_root.resolve(strict=True)
    if not resolved_root.is_dir():
        raise NotADirectoryError(f"{deploy_root} is not a directory.")

    resolved_destination = destination_path.resolve()
    if _is_relative_to(resolved_destination, resolved_root):
        raise ValueError("destination_path must be outside the deploy root.")

    selected_paths = tuple(_select_snapshot_paths(resolved_root))
    if "dari.yml" not in selected_paths:
        raise ValueError("Deploy root must contain a top-level dari.yml file.")

    resolved_destination.parent.mkdir(parents=True, exist_ok=True)
    with resolved_destination.open("wb") as raw_file:
        with gzip.GzipFile(
            filename="",
            mode="wb",
            fileobj=raw_file,
            mtime=0,
        ) as gzip_file:
            with tarfile.open(
                fileobj=gzip_file, mode="w", format=tarfile.PAX_FORMAT
            ) as archive:
                for relative_path in selected_paths:
                    full_path = resolved_root / relative_path
                    tar_info, file_object = _build_tar_member(
                        full_path, PurePosixPath(relative_path)
                    )
                    with file_object:
                        archive.addfile(tar_info, fileobj=file_object)

    return BuiltSourceSnapshot(
        archive_path=resolved_destination,
        archive_sha256=_sha256_file(resolved_destination),
        size_bytes=resolved_destination.stat().st_size,
        included_paths=selected_paths,
        origin=detect_source_snapshot_origin(environ),
        audit_metadata=collect_source_snapshot_audit_metadata(
            resolved_root, environ=environ
        ),
    )


def extract_source_snapshot_archive(archive_path: Path, target_dir: Path) -> None:
    """Safely extract a source snapshot into a target directory."""
    resolved_archive = archive_path.resolve(strict=True)
    target_dir.mkdir(parents=True, exist_ok=True)
    resolved_target = target_dir.resolve()

    with tarfile.open(resolved_archive, mode="r:gz") as archive:
        for member in archive.getmembers():
            if member.issym() or member.islnk():
                _validate_archive_link_member(member)
                continue
            _validate_archive_member(member)
            destination = (resolved_target / member.name).resolve()
            if not _is_relative_to(destination, resolved_target):
                raise ValueError(
                    f"Archive member {member.name!r} would extract outside the target."
                )

            if member.isdir():
                destination.mkdir(parents=True, exist_ok=True)
                destination.chmod(0o755)
                continue

            destination.parent.mkdir(parents=True, exist_ok=True)
            extracted = archive.extractfile(member)
            if extracted is None:
                raise ValueError(f"Archive member {member.name!r} had no file payload.")
            with extracted, destination.open("wb") as output_file:
                shutil.copyfileobj(extracted, output_file, length=CHUNK_SIZE)
            destination.chmod(member.mode)


def collect_source_snapshot_audit_metadata(
    deploy_root: Path, *, environ: Mapping[str, str] | None = None
) -> SourceSnapshotAuditMetadata:
    """Collect best-effort Git and CI metadata for a deploy root."""
    env = os.environ if environ is None else environ
    git_metadata = _collect_git_metadata(deploy_root)

    ci_provider = None
    ci_run_id = None
    ci_run_url = None
    if env.get("GITHUB_ACTIONS") == "true":
        ci_provider = "github_actions"
        ci_run_id = env.get("GITHUB_RUN_ID")
        server_url = env.get("GITHUB_SERVER_URL")
        repository = env.get("GITHUB_REPOSITORY")
        if server_url and repository and ci_run_id:
            ci_run_url = (
                f"{server_url.rstrip('/')}/{repository}/actions/runs/{ci_run_id}"
            )

    return SourceSnapshotAuditMetadata(
        git_commit_sha=git_metadata.git_commit_sha,
        git_ref=git_metadata.git_ref,
        git_dirty=git_metadata.git_dirty,
        ci_provider=ci_provider,
        ci_run_id=ci_run_id,
        ci_run_url=ci_run_url,
    )


def detect_source_snapshot_origin(
    environ: Mapping[str, str] | None = None,
) -> SourceSnapshotOrigin:
    """Detect whether a snapshot is coming from local CLI or CI."""
    env = os.environ if environ is None else environ
    if env.get("GITHUB_ACTIONS") == "true" or env.get("CI") == "true":
        return SourceSnapshotOrigin.CI
    return SourceSnapshotOrigin.LOCAL_CLI


def _select_snapshot_paths(deploy_root: Path) -> list[str]:
    git_paths = _git_snapshot_paths(deploy_root)
    if git_paths is not None:
        return git_paths

    selected_paths: list[str] = []
    for current_root, directory_names, file_names in os.walk(deploy_root):
        directory_names[:] = sorted(
            name
            for name in directory_names
            if name not in EXCLUDED_FALLBACK_DIRECTORY_NAMES
        )

        root_path = Path(current_root)
        for file_name in sorted(file_names):
            if file_name in EXCLUDED_FALLBACK_FILE_NAMES:
                continue

            full_path = root_path / file_name
            relative_path = full_path.relative_to(deploy_root)
            _ensure_allowed_snapshot_path(full_path, relative_path)
            selected_paths.append(relative_path.as_posix())

    return selected_paths


def _git_snapshot_paths(deploy_root: Path) -> list[str] | None:
    repo_root_text = _run_git(
        deploy_root, ["rev-parse", "--show-toplevel"], check=False
    )
    if repo_root_text is None:
        return None

    repo_root = Path(repo_root_text).resolve()
    relative_prefix = deploy_root.resolve().relative_to(repo_root)
    git_args = [
        "ls-files",
        "--cached",
        "--others",
        "--exclude-standard",
        "-z",
    ]
    if relative_prefix != Path("."):
        git_args.extend(["--", relative_prefix.as_posix()])

    output = _run_git(repo_root, git_args, check=True, text=False)
    if output is None:
        return None

    selected_paths: list[str] = []
    prefix = (
        PurePosixPath(relative_prefix.as_posix())
        if relative_prefix != Path(".")
        else None
    )
    for raw_path in output.split(b"\x00"):
        if not raw_path:
            continue
        repo_relative = PurePosixPath(raw_path.decode("utf-8"))
        if prefix is not None:
            try:
                relative_path = repo_relative.relative_to(prefix)
            except ValueError:
                continue
        else:
            relative_path = repo_relative

        full_path = deploy_root / Path(relative_path)
        _ensure_allowed_snapshot_path(full_path, Path(relative_path))
        selected_paths.append(relative_path.as_posix())

    selected_paths.sort()
    return selected_paths


def _build_tar_member(
    full_path: Path, relative_path: PurePosixPath
) -> tuple[tarfile.TarInfo, object]:
    _ensure_allowed_snapshot_path(full_path, Path(relative_path))
    stat_result = full_path.stat()
    tar_info = tarfile.TarInfo(relative_path.as_posix())
    tar_info.size = stat_result.st_size
    tar_info.mode = 0o755 if _is_executable(stat_result.st_mode) else 0o644
    tar_info.mtime = 0
    tar_info.uid = 0
    tar_info.gid = 0
    tar_info.uname = ""
    tar_info.gname = ""
    return tar_info, full_path.open("rb")


def _ensure_allowed_snapshot_path(full_path: Path, relative_path: Path) -> None:
    if full_path.is_symlink():
        raise ValueError(f"Source snapshot cannot include symlink {relative_path}.")

    normalized = PurePosixPath(relative_path.as_posix())
    if normalized.is_absolute() or ".." in normalized.parts:
        raise ValueError(f"Invalid snapshot path {relative_path!s}.")

    file_mode = full_path.stat().st_mode
    if not stat.S_ISREG(file_mode):
        raise ValueError(
            f"Source snapshot can only include regular files, found {relative_path!s}."
        )


def _validate_archive_member(member: tarfile.TarInfo) -> None:
    normalized = PurePosixPath(member.name)
    if normalized.is_absolute() or ".." in normalized.parts:
        raise ValueError(f"Invalid archive member path {member.name!r}.")
    if not (member.isfile() or member.isdir()):
        raise ValueError(
            f"Archive member {member.name!r} must be a regular file or directory."
        )


def _validate_archive_link_member(member: tarfile.TarInfo) -> None:
    normalized = PurePosixPath(member.name)
    if normalized.is_absolute() or ".." in normalized.parts:
        raise ValueError(f"Invalid archive member path {member.name!r}.")


def _collect_git_metadata(deploy_root: Path) -> SourceSnapshotAuditMetadata:
    repo_root_text = _run_git(
        deploy_root, ["rev-parse", "--show-toplevel"], check=False
    )
    if repo_root_text is None:
        return SourceSnapshotAuditMetadata()

    repo_root = Path(repo_root_text).resolve()
    relative_prefix = deploy_root.resolve().relative_to(repo_root)
    commit_sha = _run_git(repo_root, ["rev-parse", "HEAD"], check=True)
    branch = _run_git(
        repo_root, ["symbolic-ref", "--quiet", "--short", "HEAD"], check=False
    )

    dirty_args = ["status", "--porcelain", "--untracked-files=normal", "-z"]
    if relative_prefix != Path("."):
        dirty_args.extend(["--", relative_prefix.as_posix()])
    dirty_output = _run_git(repo_root, dirty_args, check=True, text=False)

    return SourceSnapshotAuditMetadata(
        git_commit_sha=commit_sha,
        git_ref=branch,
        git_dirty=bool(dirty_output),
    )


def _run_git(
    cwd: Path, args: Iterable[str], *, check: bool, text: bool = True
) -> str | bytes | None:
    if shutil.which("git") is None:
        return None

    completed = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        check=False,
        capture_output=True,
        text=text,
    )
    if completed.returncode != 0:
        if check:
            stderr = (
                completed.stderr.decode("utf-8")
                if isinstance(completed.stderr, bytes)
                else completed.stderr
            )
            raise RuntimeError(stderr.strip() or "git command failed")
        return None

    output = completed.stdout
    if text:
        if not isinstance(output, str):
            raise TypeError("Expected git command stdout to be text.")
        return output.strip()
    if not isinstance(output, bytes):
        raise TypeError("Expected git command stdout to be bytes.")
    return output


def _sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as file_object:
        for chunk in iter(lambda: file_object.read(CHUNK_SIZE), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def _is_executable(file_mode: int) -> bool:
    return bool(file_mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH))


def _is_relative_to(path: Path, base: Path) -> bool:
    try:
        path.relative_to(base)
    except ValueError:
        return False
    return True
