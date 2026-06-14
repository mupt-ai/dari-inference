"""Helpers for exporting session workspace contents from a runtime sandbox."""

from __future__ import annotations

from dataclasses import dataclass
import json
import uuid

from .sandboxes.runtime import RuntimeSandbox


@dataclass(frozen=True, slots=True)
class WorkspaceArchive:
    """Zip archive bytes captured from a sandbox workspace."""

    data: bytes
    filename: str
    size_bytes: int


class WorkspaceArchiveError(RuntimeError):
    """Raised when workspace archive creation fails inside the sandbox."""


class WorkspaceArchivePathError(ValueError):
    """Raised when a requested workspace path is invalid."""


async def build_workspace_zip_archive(
    sandbox: RuntimeSandbox,
    *,
    session_id: str,
    paths: list[str],
    timeout_seconds: float,
) -> WorkspaceArchive:
    """Create a zip archive containing the requested workspace directories.

    ``paths`` must contain normalized paths relative to the sandbox workspace.
    An empty list means the full workspace.
    """
    archive_path = f"/tmp/dari-workspace-{uuid.uuid4().hex}.zip"
    payload = {
        "archive_path": archive_path,
        "paths": paths,
        "workspace_root": sandbox.workspace_root,
    }
    result = await sandbox.run_command(
        command=("python3", "-c", _WORKSPACE_ZIP_SCRIPT),
        envs={"DARI_WORKSPACE_ARCHIVE_REQUEST": json.dumps(payload)},
        timeout_seconds=timeout_seconds,
    )
    if result.exit_code != 0 or result.error is not None:
        raise WorkspaceArchiveError(
            _format_command_failure(result.stderr, result.error)
        )

    try:
        response = json.loads(result.stdout.strip() or "{}")
    except json.JSONDecodeError as exc:
        raise WorkspaceArchiveError(
            "Workspace archive command returned an invalid response."
        ) from exc

    status = response.get("status")
    if status != "ok":
        message = response.get("message")
        if not isinstance(message, str) or not message:
            message = "Failed to create workspace archive."
        if status in {"invalid_path", "not_found", "not_directory"}:
            raise WorkspaceArchivePathError(message)
        raise WorkspaceArchiveError(message)

    try:
        data = await sandbox.read_file(archive_path)
    finally:
        await sandbox.run_command(
            command=("rm", "-f", archive_path),
            envs={},
            timeout_seconds=min(timeout_seconds, 30),
        )

    return WorkspaceArchive(
        data=data,
        filename=f"workspace-{session_id}.zip",
        size_bytes=len(data),
    )


def _format_command_failure(stderr: str, error: str | None) -> str:
    stderr_text = stderr.strip()
    if stderr_text:
        return f"Failed to create workspace archive. stderr: {stderr_text}"
    if error:
        return f"Failed to create workspace archive. error: {error}"
    return "Failed to create workspace archive."


_WORKSPACE_ZIP_SCRIPT = r"""
import json
import os
from pathlib import Path
import stat
import zipfile

payload = json.loads(os.environ["DARI_WORKSPACE_ARCHIVE_REQUEST"])
workspace_root = Path(payload["workspace_root"]).resolve()
archive_path = Path(payload["archive_path"])
requested_paths = payload.get("paths") or [""]


def emit(status, message=None):
    body = {"status": status}
    if message:
        body["message"] = message
    print(json.dumps(body, separators=(",", ":")))


def resolve_requested_path(raw_path):
    relative = Path(raw_path)
    candidate = (workspace_root / relative).resolve()
    if candidate != workspace_root and workspace_root not in candidate.parents:
        emit("invalid_path", f"Workspace path {raw_path!r} escapes /workspace.")
        raise SystemExit(0)
    if not candidate.exists():
        emit("not_found", f"Workspace directory {raw_path or '.'!r} does not exist.")
        raise SystemExit(0)
    if not candidate.is_dir():
        emit("not_directory", f"Workspace path {raw_path!r} is not a directory.")
        raise SystemExit(0)
    return candidate


def archive_name(path):
    relative = path.relative_to(workspace_root).as_posix()
    return relative


def add_directory(zip_file, directory):
    directory_arcname = archive_name(directory)
    if directory_arcname:
        zip_file.writestr(directory_arcname.rstrip("/") + "/", b"")
    for root, dirnames, filenames in os.walk(directory, followlinks=False):
        root_path = Path(root)
        kept_dirnames = []
        for dirname in sorted(dirnames):
            child = root_path / dirname
            try:
                mode = child.lstat().st_mode
            except OSError:
                continue
            if stat.S_ISLNK(mode):
                continue
            kept_dirnames.append(dirname)
        dirnames[:] = kept_dirnames

        for dirname in kept_dirnames:
            child = root_path / dirname
            zip_file.writestr(archive_name(child).rstrip("/") + "/", b"")

        for filename in sorted(filenames):
            child = root_path / filename
            try:
                mode = child.lstat().st_mode
            except OSError:
                continue
            if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                continue
            arcname = archive_name(child)
            if arcname:
                zip_file.write(child, arcname)


selected = [resolve_requested_path(path) for path in requested_paths]
archive_path.parent.mkdir(parents=True, exist_ok=True)
with zipfile.ZipFile(
    archive_path,
    "w",
    compression=zipfile.ZIP_DEFLATED,
    allowZip64=True,
    strict_timestamps=False,
) as zip_file:
    for directory in selected:
        add_directory(zip_file, directory)

emit("ok")
""".strip()
