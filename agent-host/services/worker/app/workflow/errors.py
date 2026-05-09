"""Centralized error helpers for session workflow orchestration."""

from __future__ import annotations

from temporalio.exceptions import ActivityError, ApplicationError, RetryState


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
    """Build a PI-compatible tool error result payload."""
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
    if isinstance(root, ApplicationError) and root.type:
        error_type = root.type
    else:
        error_type = type(root).__name__

    payload: dict[str, object] = {
        "type": error_type,
        "message": message,
    }
    if isinstance(root, ApplicationError):
        payload["non_retryable"] = root.non_retryable
    for link in chain:
        if isinstance(link, ActivityError):
            payload["activity"] = link.activity_type
            break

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
