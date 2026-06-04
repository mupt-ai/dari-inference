"""Centralized error helpers for session workflow orchestration."""

from __future__ import annotations

from temporalio.exceptions import ActivityError, ApplicationError, RetryState

from app.activity_names import (
    CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
    COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME,
    DELIVER_TOOL_CALL_WEBHOOK_ACTIVITY_NAME,
    PERSIST_EXTERNAL_TOOL_REQUEST_ACTIVITY_NAME,
    PERSIST_RUNTIME_EVENTS_ACTIVITY_NAME,
    PERSIST_RUNTIME_PROGRESS_ACTIVITY_NAME,
    RUNTIME_ADVANCE_ACTIVITY_NAME,
    PREPARE_SESSION_EXECUTION_ACTIVITY_NAME,
    PROVISION_SESSION_SANDBOX_ACTIVITY_NAME,
    RECORD_PROVIDER_COST_ACTIVITY_NAME,
    RECORD_WEBHOOK_DELIVERY_FAILED_ACTIVITY_NAME,
    RUN_PROVIDER_CALL_ACTIVITY_NAME,
    RUN_TOOL_CALL_ACTIVITY_NAME,
    SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME,
)

_ACTIVITY_TIMEOUT_MESSAGES = {
    CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME: "Message Queue Timed Out",
    PREPARE_SESSION_EXECUTION_ACTIVITY_NAME: "Session Preparation Timed Out",
    PROVISION_SESSION_SANDBOX_ACTIVITY_NAME: "Sandbox Provisioning Timed Out",
    RUN_PROVIDER_CALL_ACTIVITY_NAME: "LLM Tool Call Timed Out",
    RUN_TOOL_CALL_ACTIVITY_NAME: "Tool Call Timed Out",
    RECORD_PROVIDER_COST_ACTIVITY_NAME: "Usage Recording Timed Out",
    RUNTIME_ADVANCE_ACTIVITY_NAME: "Agent Runtime Timed Out",
    PERSIST_RUNTIME_EVENTS_ACTIVITY_NAME: "Session Persistence Timed Out",
    PERSIST_RUNTIME_PROGRESS_ACTIVITY_NAME: "Session Persistence Timed Out",
    PERSIST_EXTERNAL_TOOL_REQUEST_ACTIVITY_NAME: "Tool Request Persistence Timed Out",
    DELIVER_TOOL_CALL_WEBHOOK_ACTIVITY_NAME: "Tool Webhook Timed Out",
    RECORD_WEBHOOK_DELIVERY_FAILED_ACTIVITY_NAME: "Webhook Failure Recording Timed Out",
    SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME: "Sandbox Suspension Timed Out",
    COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME: "Message Completion Timed Out",
}


def is_non_retryable_failure(exc: BaseException) -> bool:
    """True iff the cause chain contains ``ApplicationError(non_retryable=True)``."""
    current: BaseException | None = exc
    while current is not None:
        if isinstance(current, ApplicationError) and current.non_retryable:
            return True
        current = current.__cause__
    return False


def activity_timed_out(exc: ActivityError) -> bool:
    """True when Temporal reports the activity failed because it timed out."""
    return exc.retry_state == RetryState.TIMEOUT


def build_tool_error_result(message: str) -> dict[str, object]:
    """Build a Pi-compatible tool error result payload."""
    truncated = message[:2000]
    return {
        "content": [{"type": "text", "text": truncated}],
        "details": {"error": truncated},
    }


def tool_activity_failure_message(
    *,
    tool_name: str,
    error: dict[str, object],
) -> str:
    """Build the user-facing message for a failed tool activity."""
    message = error.get("message")
    if not isinstance(message, str) or not message:
        message = "Tool activity failed."
    return f"Tool {tool_name} failed: {message}"


def extract_failure_error(exc: BaseException) -> dict[str, object]:
    """Unwrap a Temporal failure cause chain into a user-facing error payload.

    Temporal wraps the real failure inside one or more ``ActivityError`` layers
    whose ``str()`` is just ``"Activity task failed"``. Walk ``__cause__`` to
    reach the innermost failure (usually an ``ApplicationError`` carrying the
    message from the activity) and surface that as the user-visible ``message``.
    """
    chain: list[BaseException] = []
    current: BaseException | None = exc
    while current is not None:
        chain.append(current)
        current = current.__cause__

    root: BaseException = chain[-1]
    for link in reversed(chain):
        if isinstance(link, ApplicationError):
            root = link
            break

    message = getattr(root, "message", None) or str(root) or type(root).__name__
    activity_name = _activity_name_from_chain(chain)
    timed_out = _activity_timeout_from_chain(chain)
    if timed_out:
        message = _activity_timeout_message(activity_name)
    if isinstance(root, ApplicationError) and root.type:
        error_type = root.type
    else:
        error_type = type(root).__name__

    payload: dict[str, object] = {
        "type": error_type,
        "message": message,
    }
    if timed_out:
        payload["reason"] = "activity_timeout"
    if isinstance(root, ApplicationError):
        payload["non_retryable"] = root.non_retryable
    if activity_name is not None:
        payload["activity"] = activity_name

    cause_chain: list[dict[str, str]] = []
    seen_messages: set[str] = set()
    for link in chain:
        link_message = getattr(link, "message", None) or str(link)
        if not link_message or link_message in seen_messages:
            continue
        seen_messages.add(link_message)
        cause_chain.append({"type": type(link).__name__, "message": link_message})
    if len(cause_chain) > 1:
        payload["cause_chain"] = cause_chain

    return payload


def _activity_name_from_chain(chain: list[BaseException]) -> str | None:
    for link in chain:
        if isinstance(link, ActivityError):
            return link.activity_type
    return None


def _activity_timeout_from_chain(chain: list[BaseException]) -> bool:
    return any(
        isinstance(link, ActivityError) and activity_timed_out(link) for link in chain
    )


def _activity_timeout_message(activity_name: str | None) -> str:
    if activity_name is None:
        return "Activity Timed Out"
    return _ACTIVITY_TIMEOUT_MESSAGES.get(activity_name, "Activity Timed Out")
