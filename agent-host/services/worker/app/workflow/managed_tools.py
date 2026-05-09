"""Host-managed PI tool handling for the session workflow."""

from __future__ import annotations

from datetime import timedelta

from temporalio.exceptions import ActivityError, ApplicationError

from agent_host.contracts import (
    PiCompletedToolCall,
    PiManagedCustomTool,
    PiToolExecutionRequest,
    PiTurnPrepared,
    SessionTurnEvent,
)
from app.workflow.activity_client import SessionWorkflowActivityClient
from app.workflow.errors import (
    activity_timed_out,
    build_tool_error_result,
    extract_failure_error,
    tool_activity_failure_message,
)
from app.workflow.events import (
    managed_tool_activity_failed_event,
    managed_tool_requested_event,
)
from app.workflow.retry_policies import (
    SINGLE_ATTEMPT_ACTIVITY_RETRY_POLICY,
    managed_custom_tool_retry_policy,
    managed_custom_tool_schedule_to_close_timeout,
)
from app.workflow.timeouts import TOOL_ACTIVITY_TIMEOUT, TOOL_SCHEDULE_TIMEOUT


class ManagedToolHandler:
    """Executes built-in and manifest-managed custom PI tools."""

    def __init__(self, activities: SessionWorkflowActivityClient) -> None:
        self._activities = activities

    async def handle(
        self,
        *,
        session_id: str,
        message_id: str,
        prepared: PiTurnPrepared,
        tool_call_id: str,
        tool_call_id_for_result: str,
        tool_name: str,
        args: object,
        all_events: list[SessionTurnEvent],
    ) -> dict[str, object]:
        request_event = managed_tool_requested_event(
            tool_call_id=tool_call_id,
            tool_name=tool_name,
            arguments=args,
            attempt=prepared.attempt,
        )
        all_events.append(request_event)
        await self._activities.persist_pi_events(
            session_id=session_id,
            message_id=message_id,
            events=(request_event,),
        )

        managed_custom_tool = managed_custom_tool_by_name(prepared, tool_name)
        if managed_custom_tool is None:
            tool_retry_policy = SINGLE_ATTEMPT_ACTIVITY_RETRY_POLICY
            per_attempt_timeout = TOOL_ACTIVITY_TIMEOUT
            schedule_timeout = TOOL_SCHEDULE_TIMEOUT
        else:
            tool_retry_policy = managed_custom_tool_retry_policy(managed_custom_tool)
            per_attempt_timeout = managed_custom_tool_attempt_timeout(
                managed_custom_tool
            )
            schedule_timeout = managed_custom_tool_schedule_to_close_timeout(
                retry_policy=tool_retry_policy,
                per_attempt_timeout=per_attempt_timeout,
            )
        try:
            completed = await self._activities.run_tool_call(
                session_id=session_id,
                message_id=message_id,
                request=PiToolExecutionRequest(
                    tool_call_id=tool_call_id,
                    tool_name=tool_name,
                    raw_arguments=args,
                    args=args,
                ),
                start_to_close_timeout=per_attempt_timeout,
                schedule_to_close_timeout=schedule_timeout,
                retry_policy=tool_retry_policy,
            )
        except ActivityError as exc:
            completed = _managed_custom_tool_fallback(exc, tool_call_id)
            if completed is None and activity_timed_out(exc):
                error = extract_failure_error(exc)
                error_message = tool_activity_failure_message(
                    tool_name=tool_name,
                    error=error,
                )
                failure_event = managed_tool_activity_failed_event(
                    tool_call_id=tool_call_id,
                    tool_name=tool_name,
                    error_message=error_message,
                    activity=error.get("activity"),
                )
                all_events.append(failure_event)
                await self._activities.persist_pi_events(
                    session_id=session_id,
                    message_id=message_id,
                    events=(failure_event,),
                )
                completed = PiCompletedToolCall(
                    tool_call_id=tool_call_id,
                    result=build_tool_error_result(error_message),
                    is_error=True,
                )
            if completed is None:
                raise
        return {
            "type": "tool_result",
            "callId": tool_call_id_for_result,
            "result": completed.result,
            "isError": completed.is_error,
        }


def managed_custom_tool_by_name(
    prepared: PiTurnPrepared,
    tool_name: str,
) -> PiManagedCustomTool | None:
    """Return the prepared managed custom tool matching ``tool_name``."""
    for tool in prepared.managed_custom_tools:
        if tool.name == tool_name:
            return tool
    return None


def managed_custom_tool_attempt_timeout(tool: PiManagedCustomTool) -> timedelta:
    """Return the per-attempt timeout for a managed custom tool activity."""
    requested = (
        timedelta(seconds=tool.timeout_seconds + 2)
        if tool.timeout_seconds
        else TOOL_ACTIVITY_TIMEOUT
    )
    return min(requested, TOOL_ACTIVITY_TIMEOUT)


def _managed_custom_tool_fallback(
    exc: ActivityError,
    tool_call_id: str,
) -> PiCompletedToolCall | None:
    cause = exc.cause
    if not (
        isinstance(cause, ApplicationError)
        and cause.type == "ManagedCustomToolError"
        and cause.details
        and isinstance(cause.details[0], dict)
    ):
        return None

    details = cause.details[0]
    return PiCompletedToolCall(
        tool_call_id=details.get("tool_call_id", tool_call_id),
        result=details.get(
            "result",
            {
                "content": [
                    {
                        "type": "text",
                        "text": "Managed custom tool failed.",
                    }
                ],
                "details": {"error": "Managed custom tool failed."},
            },
        ),
        is_error=True,
    )
