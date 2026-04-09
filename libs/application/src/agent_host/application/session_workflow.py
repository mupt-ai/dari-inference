"""Shared workflow identity for durable session execution."""

from __future__ import annotations

SESSION_WORKFLOW_NAME = "session_workflow"
SESSION_WORKFLOW_WAKE_SIGNAL = "wake"
SESSION_WORKFLOW_SHUTDOWN_SIGNAL = "shutdown"
SESSION_WORKFLOW_STATE_QUERY = "get_state"


def build_session_workflow_id(session_id: str) -> str:
    """Return the canonical workflow ID for one session."""
    return session_id
