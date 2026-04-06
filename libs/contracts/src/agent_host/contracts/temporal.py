"""Temporal workflow contracts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

SessionWorkflowTrigger = Literal["message_enqueued", "resume", "manual"]


@dataclass(frozen=True, slots=True)
class SessionWorkflowInput:
    """Startup payload for one durable session workflow."""

    session_id: str
    idle_timeout_seconds: int | None = None


@dataclass(frozen=True, slots=True)
class SessionWorkflowWakeSignal:
    """Signal payload used to wake an existing session workflow."""

    trigger: SessionWorkflowTrigger


def build_session_workflow_id(session_id: str) -> str:
    """Return the canonical workflow ID for one session."""
    return f"session:{session_id}"
