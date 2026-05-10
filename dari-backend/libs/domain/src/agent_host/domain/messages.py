"""Message domain types."""

from __future__ import annotations

from enum import StrEnum


class MessageStatus(StrEnum):
    """Supported message lifecycle states."""

    QUEUED = "queued"
    RUNNING = "running"
    WAITING_FOR_TOOL = "waiting_for_tool"
    COMPLETED = "completed"
    FAILED = "failed"
