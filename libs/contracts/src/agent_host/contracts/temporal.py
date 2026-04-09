"""Temporal workflow contracts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

SESSION_WORKFLOW_NAME = "session_workflow"
SessionWorkflowTrigger = Literal["message_enqueued", "resume", "manual"]
CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME = "claim_next_queued_message"
PREPARE_SESSION_EXECUTION_ACTIVITY_NAME = "prepare_session_execution"
RUN_TURN_STUB_ACTIVITY_NAME = "run_turn_stub"
COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME = "complete_processed_message"
SessionTurnStatus = Literal["completed", "failed"]


@dataclass(frozen=True, slots=True)
class SessionWorkflowInput:
    """Startup payload for one durable session workflow."""

    session_id: str
    idle_timeout_seconds: int | None = None


@dataclass(frozen=True, slots=True)
class SessionWorkflowWakeSignal:
    """Signal payload used to wake an existing session workflow."""

    trigger: str


@dataclass(frozen=True, slots=True)
class SessionWorkflowState:
    """Queryable session workflow state for tests and observability."""

    session_id: str | None
    wake_count: int
    shutdown_requested: bool
    current_message_id: str | None = None
    processed_message_count: int = 0


@dataclass(frozen=True, slots=True)
class ClaimedQueuedMessage:
    """Minimal claimed-message ref carried inside the workflow."""

    session_id: str
    message_id: str


@dataclass(frozen=True, slots=True)
class PreparedSessionExecution:
    """Version-pinned execution refs prepared for one claimed message."""

    session_id: str
    message_id: str
    version_id: str
    manifest_json: dict[str, object]
    runtime_metadata_json: dict[str, object] | None


@dataclass(frozen=True, slots=True)
class SessionTurnResult:
    """Normalized result for one session workflow turn attempt."""

    status: SessionTurnStatus
    output: dict[str, object] | None = None


def build_session_workflow_id(session_id: str) -> str:
    """Return the canonical workflow ID for one session."""
    return f"session:{session_id}"
