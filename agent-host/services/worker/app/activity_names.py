"""Temporal activity names for the session workflow worker."""

from __future__ import annotations

CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME = "claim_next_queued_message"
PREPARE_SESSION_EXECUTION_ACTIVITY_NAME = "prepare_session_execution"
PROVISION_SESSION_SANDBOX_ACTIVITY_NAME = "provision_session_sandbox"
RUN_TOOL_CALL_ACTIVITY_NAME = "run_tool_call"
RUN_PROVIDER_CALL_ACTIVITY_NAME = "run_provider_call"
RECORD_PROVIDER_COST_ACTIVITY_NAME = "record_provider_cost"
PI_STEPPABLE_ADVANCE_ACTIVITY_NAME = "pi_steppable_advance"
PERSIST_PI_KERNEL_PROGRESS_ACTIVITY_NAME = "persist_pi_kernel_progress"
SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME = "suspend_session_sandbox_if_present"
COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME = "complete_processed_message"

# Pi-loop kernel activities. The TypeScript child workflow schedules these on
# the session worker task queue so native PI execution can run inside the
# session sandbox instead of the trusted workflow worker process.
PI_LOOP_INITIALIZE_ACTIVITY_NAME = "pi_loop_initialize"
PI_LOOP_STEP_ACTIVITY_NAME = "pi_loop_step"
