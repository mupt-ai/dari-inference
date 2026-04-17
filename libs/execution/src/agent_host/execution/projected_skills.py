"""Projection and safe materialization helpers for manifest-declared bundle skills."""

from __future__ import annotations

import gzip
import io
import os
import shutil
import tarfile
import time
import contextlib
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from uuid import uuid4

from agent_host.contracts import AgentManifest

from .storage.source_snapshots import CHUNK_SIZE, extract_source_snapshot_archive

PROJECTED_SKILLS_ROOT_PREFIX = PurePosixPath("/tmp/dari-projected-bundles")
READY_MARKER_NAME = ".ready"
LOCK_TIMEOUT_SECONDS = 10.0
LOCK_POLL_SECONDS = 0.05


def build_projected_skills_root(version_id: str) -> str:
    """Return the stable absolute root used for one version's projected skills."""
    normalized = version_id.strip()
    if not normalized or "/" in normalized:
        raise ValueError("version_id must be a non-empty slash-free string.")
    return str(PROJECTED_SKILLS_ROOT_PREFIX / normalized)


def build_projected_skills_archive(
    *,
    source_archive_bytes: bytes,
    manifest: AgentManifest,
) -> bytes | None:
    """Build a deterministic tar.gz containing only the declared skill subtree."""
    if not manifest.skills:
        return None

    with TemporaryDirectory(prefix="agent-host-projected-skills-") as temp_dir:
        temp_root = Path(temp_dir)
        source_archive_path = temp_root / "source-bundle.tar.gz"
        source_archive_path.write_bytes(source_archive_bytes)
        extracted_root = temp_root / "source-bundle"
        extract_source_snapshot_archive(source_archive_path, extracted_root)

        selected_paths = _collect_projected_skill_paths(
            extracted_root=extracted_root,
            manifest=manifest,
        )
        buffer = io.BytesIO()
        with gzip.GzipFile(
            filename="",
            mode="wb",
            fileobj=buffer,
            mtime=0,
        ) as gzip_file:
            with tarfile.open(
                fileobj=gzip_file, mode="w", format=tarfile.PAX_FORMAT
            ) as archive:
                for relative_path in selected_paths:
                    full_path = extracted_root / relative_path
                    tar_info = tarfile.TarInfo(relative_path.as_posix())
                    tar_info.size = full_path.stat().st_size
                    tar_info.mode = 0o644
                    tar_info.mtime = 0
                    tar_info.uid = 0
                    tar_info.gid = 0
                    tar_info.uname = ""
                    tar_info.gname = ""
                    with full_path.open("rb") as file_object:
                        archive.addfile(tar_info, fileobj=file_object)
        return buffer.getvalue()


def materialize_projected_skills_archive(
    *,
    archive_bytes: bytes,
    target_root: Path,
) -> None:
    """Safely and idempotently materialize one projected archive on local disk."""
    resolved_target = target_root.resolve()
    resolved_target.parent.mkdir(parents=True, exist_ok=True)
    ready_marker = resolved_target / READY_MARKER_NAME
    if ready_marker.is_file():
        return

    lock_dir = resolved_target.parent / f".{resolved_target.name}.lock"
    deadline = time.monotonic() + LOCK_TIMEOUT_SECONDS
    while True:
        try:
            lock_dir.mkdir()
            break
        except FileExistsError:
            if ready_marker.is_file():
                return
            if time.monotonic() >= deadline:
                raise RuntimeError(
                    f"Timed out waiting to materialize projected skills at {resolved_target!s}."
                )
            time.sleep(LOCK_POLL_SECONDS)

    temp_root = resolved_target.parent / f".{resolved_target.name}.tmp-{uuid4().hex}"
    try:
        if ready_marker.is_file():
            return
        if temp_root.exists():
            shutil.rmtree(temp_root)
        temp_root.mkdir(parents=True, exist_ok=True)
        _extract_projected_archive_bytes(archive_bytes, temp_root)
        (temp_root / READY_MARKER_NAME).write_text("ok\n", encoding="utf-8")
        if resolved_target.exists():
            shutil.rmtree(resolved_target)
        os.replace(temp_root, resolved_target)
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)
        with contextlib.suppress(FileNotFoundError):
            lock_dir.rmdir()


def _collect_projected_skill_paths(
    *,
    extracted_root: Path,
    manifest: AgentManifest,
) -> tuple[PurePosixPath, ...]:
    selected_paths: list[PurePosixPath] = []
    seen: set[PurePosixPath] = set()
    for skill in manifest.skills:
        source_dir = extracted_root / skill.source_path
        if not source_dir.is_dir():
            raise RuntimeError(
                f"Declared skill source_path {skill.source_path!r} was missing from the pinned bundle."
            )
        for full_path in sorted(source_dir.rglob("*")):
            if full_path.is_dir():
                continue
            if full_path.is_symlink() or not full_path.is_file():
                raise RuntimeError(
                    f"Projected skill path {full_path.relative_to(extracted_root)!s} must be a regular file."
                )
            relative_path = PurePosixPath(
                full_path.relative_to(extracted_root).as_posix()
            )
            if relative_path in seen:
                continue
            seen.add(relative_path)
            selected_paths.append(relative_path)
    return tuple(selected_paths)


def _extract_projected_archive_bytes(archive_bytes: bytes, target_root: Path) -> None:
    target_root.mkdir(parents=True, exist_ok=True)
    resolved_target = target_root.resolve()
    with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:gz") as archive:
        for member in archive.getmembers():
            _validate_projected_archive_member(member)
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
            destination.chmod(0o644)


def _validate_projected_archive_member(member: tarfile.TarInfo) -> None:
    normalized = PurePosixPath(member.name)
    if normalized.is_absolute() or ".." in normalized.parts:
        raise ValueError(f"Invalid archive member path {member.name!r}.")
    if member.issym() or member.islnk():
        raise ValueError(f"Archive member {member.name!r} cannot be a link.")
    if not (member.isfile() or member.isdir()):
        raise ValueError(
            f"Archive member {member.name!r} must be a regular file or directory."
        )


def _is_relative_to(path: Path, base: Path) -> bool:
    try:
        path.relative_to(base)
    except ValueError:
        return False
    return True
