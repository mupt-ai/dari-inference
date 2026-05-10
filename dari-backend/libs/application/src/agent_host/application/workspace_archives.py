"""Application service for downloading session workspace archives."""

from __future__ import annotations

from pathlib import PurePosixPath

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.db import SessionSandbox, lookup_session_for_principal
from agent_host.domain import SessionSandboxStatus
from agent_host.execution.sandboxes.sessions import SessionSandboxManager
from agent_host.execution.workspace_archive import (
    WorkspaceArchive,
    WorkspaceArchiveError,
    WorkspaceArchivePathError as ExecutionWorkspaceArchivePathError,
    build_workspace_zip_archive,
)

from .errors import (
    SessionAccessError,
    SessionNotFoundError,
    WorkspaceArchivePathError,
    WorkspaceArchiveUnavailableError,
)


class WorkspaceArchiveService:
    """Create downloadable zip archives from live session workspaces."""

    def __init__(
        self,
        *,
        session_sandbox_manager: SessionSandboxManager,
        timeout_seconds: int,
    ) -> None:
        self._session_sandbox_manager = session_sandbox_manager
        self._timeout_seconds = timeout_seconds

    async def create_workspace_archive(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        principal_id: str,
        paths: list[str],
    ) -> WorkspaceArchive:
        """Return a zip archive for the requested paths in a session workspace."""
        lookup = await lookup_session_for_principal(
            session,
            session_id=session_id,
            principal_id=principal_id,
        )
        if lookup.record is None:
            if not lookup.exists:
                raise SessionNotFoundError(f"Unknown session {session_id!r}.")
            raise SessionAccessError(
                f"Organization {principal_id!r} cannot access session {session_id!r}."
            )

        sandbox_record = (
            await session.execute(
                select(SessionSandbox).where(SessionSandbox.session_id == session_id)
            )
        ).scalar_one_or_none()
        if sandbox_record is None:
            raise WorkspaceArchiveUnavailableError(
                f"Session {session_id!r} has no workspace sandbox yet."
            )
        if sandbox_record.status in {
            SessionSandboxStatus.CLOSED,
            SessionSandboxStatus.ERROR,
        }:
            raise WorkspaceArchiveUnavailableError(
                f"Session {session_id!r} workspace sandbox is {sandbox_record.status.value}."
            )
        if sandbox_record.provider_handle_json is None:
            raise WorkspaceArchiveUnavailableError(
                f"Session {session_id!r} workspace sandbox is not reconnectable."
            )

        normalized_paths = normalize_workspace_archive_paths(paths)
        try:
            acquisition = (
                await self._session_sandbox_manager.connect_existing_session_sandbox(
                    session_sandbox_id=sandbox_record.id,
                )
            )
            return await build_workspace_zip_archive(
                acquisition.sandbox,
                session_id=session_id,
                paths=normalized_paths,
                timeout_seconds=self._timeout_seconds,
            )
        except ExecutionWorkspaceArchivePathError as exc:
            raise WorkspaceArchivePathError(str(exc)) from exc
        except WorkspaceArchiveError as exc:
            raise WorkspaceArchiveUnavailableError(str(exc)) from exc
        except RuntimeError as exc:
            raise WorkspaceArchiveUnavailableError(str(exc)) from exc


def normalize_workspace_archive_paths(paths: list[str]) -> list[str]:
    """Normalize user-provided /workspace subdirectory selectors."""
    normalized: list[str] = []
    seen: set[str] = set()
    for raw_path in paths:
        path = _normalize_workspace_path(raw_path)
        if path == "":
            return [""]
        if path in seen:
            continue
        normalized.append(path)
        seen.add(path)
    return normalized


def _normalize_workspace_path(raw_path: str) -> str:
    value = raw_path.strip()
    if value in {"", ".", "/", "/workspace", "/workspace/"}:
        return ""
    if value.startswith("/workspace/"):
        value = value[len("/workspace/") :]
    elif value.startswith("/"):
        raise WorkspaceArchivePathError(
            "Workspace archive paths must be relative to /workspace."
        )

    path = PurePosixPath(value)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise WorkspaceArchivePathError(
            "Workspace archive paths must stay within /workspace."
        )
    return path.as_posix()
