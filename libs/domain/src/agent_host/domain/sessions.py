"""Session domain types."""

from __future__ import annotations

from enum import StrEnum
from pathlib import PurePosixPath


class SessionStatus(StrEnum):
    """Supported session lifecycle states."""

    IDLE = "idle"
    RUNNING = "running"
    TERMINATED = "terminated"


class SessionSandboxStatus(StrEnum):
    """Supported session-owned sandbox lifecycle states."""

    ACTIVE = "active"
    STOPPED = "stopped"
    CLOSED = "closed"
    ERROR = "error"


def build_session_runtime_object_key(session_id: str, runtime_kind: str) -> str:
    """Build the internal object-store key for one session runtime artifact."""
    normalized_session_id = session_id.strip()
    if not normalized_session_id:
        raise ValueError("session_id must be non-empty.")

    normalized_runtime_kind = runtime_kind.strip()
    if not normalized_runtime_kind:
        raise ValueError("runtime_kind must be non-empty.")

    return str(
        PurePosixPath(
            "session-runtimes",
            normalized_runtime_kind,
            normalized_session_id,
            "session.jsonl",
        )
    )


def build_session_runtime_snapshot_object_key(
    session_id: str,
    runtime_kind: str,
) -> str:
    """Build the internal object-store key for one PI workflow snapshot bundle."""
    normalized_session_id = session_id.strip()
    if not normalized_session_id:
        raise ValueError("session_id must be non-empty.")

    normalized_runtime_kind = runtime_kind.strip()
    if not normalized_runtime_kind:
        raise ValueError("runtime_kind must be non-empty.")

    return str(
        PurePosixPath(
            "session-runtimes",
            normalized_runtime_kind,
            normalized_session_id,
            "workflow-snapshot.json",
        )
    )
