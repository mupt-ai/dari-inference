"""Shared workflow identity for durable session execution."""

from __future__ import annotations

SESSION_WORKFLOW_NAME = "session_workflow"
STARTER_AGENT_WORKFLOW_NAME = "starter_agent_publish_workflow"
SESSION_WORKFLOW_WAKE_SIGNAL = "wake"
SESSION_WORKFLOW_SHUTDOWN_SIGNAL = "shutdown"
SESSION_WORKFLOW_EXTERNAL_TOOL_RESULT_SIGNAL = "external_tool_result"
SESSION_WORKFLOW_STATE_QUERY = "get_state"
