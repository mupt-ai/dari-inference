"""Temporal activity names for the session workflow worker."""

from __future__ import annotations

CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME = "claim_next_queued_message"
PREPARE_SESSION_EXECUTION_ACTIVITY_NAME = "prepare_session_execution"
INITIALIZE_PI_SESSION_EXECUTION_ACTIVITY_NAME = "initialize_pi_session_execution"
RUN_PI_STEP_ACTIVITY_NAME = "run_pi_step"
RUN_PI_LLM_CALL_ACTIVITY_NAME = "run_pi_llm_call"
RUN_PI_TOOL_CALL_ACTIVITY_NAME = "run_pi_tool_call"
CLOSE_PI_SESSION_EXECUTION_ACTIVITY_NAME = "close_pi_session_execution"
INITIALIZE_PI_WORKFLOW_STATE_ACTIVITY_NAME = "pi_initialize_workflow_state"
STEP_PI_WORKFLOW_STATE_ACTIVITY_NAME = "pi_step_workflow_state"
PERSIST_PI_KERNEL_PROGRESS_ACTIVITY_NAME = "persist_pi_kernel_progress"
RUN_PI_PROVIDER_CALL_ACTIVITY_NAME = "run_pi_provider_call"
RUN_PI_COMPACTION_ACTIVITY_NAME = "run_pi_compaction"
SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME = (
    "suspend_session_sandbox_if_present"
)
COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME = "complete_processed_message"
