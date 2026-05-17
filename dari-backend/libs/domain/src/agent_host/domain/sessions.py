"""Session domain types."""

from __future__ import annotations

from enum import StrEnum


class SessionStatus(StrEnum):
    """Supported session lifecycle states."""

    IDLE = "idle"
    RUNNING = "running"
    TERMINATED = "terminated"


class SessionBatchStatus(StrEnum):
    """Supported aggregate and per-item session batch states."""

    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    PARTIAL_FAILED = "partial_failed"


class SessionSandboxStatus(StrEnum):
    """Supported session-owned sandbox lifecycle states."""

    ACTIVE = "active"
    STOPPED = "stopped"
    CLOSED = "closed"
    ERROR = "error"
