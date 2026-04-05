"""Message domain types."""

from __future__ import annotations

from enum import StrEnum


class MessageStatus(StrEnum):
    """Supported message lifecycle states."""

    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
