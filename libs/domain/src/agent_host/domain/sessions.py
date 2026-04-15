"""Session domain types."""

from __future__ import annotations

from enum import StrEnum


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
