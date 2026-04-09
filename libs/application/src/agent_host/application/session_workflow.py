"""Shared workflow identity for durable session execution."""

from __future__ import annotations

SESSION_WORKFLOW_NAME = "session_workflow"
SESSION_WORKFLOW_ID_PREFIX = "session:"
SESSION_WORKFLOW_WAKE_SIGNAL = "wake"
SESSION_WORKFLOW_SHUTDOWN_SIGNAL = "shutdown"
SESSION_WORKFLOW_STATE_QUERY = "get_state"


def build_session_workflow_id(session_id: str) -> str:
    """Return the canonical workflow ID for one session."""
    return f"{SESSION_WORKFLOW_ID_PREFIX}{session_id}"


def parse_session_workflow_id(workflow_id: str) -> str:
    """Extract the session ID from a canonical workflow ID."""
    return workflow_id.removeprefix(SESSION_WORKFLOW_ID_PREFIX)
