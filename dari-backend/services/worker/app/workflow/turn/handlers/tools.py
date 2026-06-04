"""Runtime tool action handling for the session workflow."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta

from temporalio import workflow
from temporalio.exceptions import ActivityError, ApplicationError, CancelledError

from agent_host.contracts import (
    ExternalToolResultSignal,
    RuntimeCompletedToolCall,
    RuntimeManagedCustomTool,
    RuntimeToolCallRequest,
    RuntimeTurnPrepared,
    SessionTurnEvent,
)
from agent_host.contracts.external_custom_tools import (
    external_tool_error_result,
    normalize_external_tool_result,
    validate_external_tool_arguments,
)
from app.workflow.activities.client import SessionWorkflowActivityClient
from app.workflow.activities.retry_policies import (
    SINGLE_ATTEMPT_ACTIVITY_RETRY_POLICY,
    managed_custom_tool_retry_policy,
    managed_custom_tool_schedule_to_close_timeout,
)
from app.workflow.activities.timeouts import (
    TOOL_ACTIVITY_TIMEOUT,
    TOOL_SCHEDULE_TIMEOUT,
)
from app.workflow.turn.errors import (
    activity_timed_out,
    build_tool_error_result,
    extract_failure_error,
    tool_activity_failure_message,
)


class ExternalToolHandler:
    """Requests caller-executed tools and waits for their result signal."""

    def __init__(
        self,
        *,
        activities: SessionWorkflowActivityClient,
        shutdown_requested: Callable[[], bool],
        get_external_tool_result: Callable[[], ExternalToolResultSignal | None],
        set_external_tool_result: Callable[[ExternalToolResultSignal | None], None],
    ) -> None:
        self._activities = activities
        self._shutdown_requested = shutdown_requested
        self._get_external_tool_result = get_external_tool_result
        self._set_external_tool_result = set_external_tool_result

    @staticmethod
    def can_handle(prepared: RuntimeTurnPrepared, tool_name: str) -> bool:
        """Return whether ``tool_name`` is a caller-executed external tool."""
        return any(tool.name == tool_name for tool in prepared.external_custom_tools)

    async def handle(
        self,
        *,
        session_id: str,
        message_id: str,
        prepared: RuntimeTurnPrepared,
        tool_call_id: str,
        tool_call_id_for_result: str,
        tool_name: str,
        args: object,
        all_events: list[SessionTurnEvent],
    ) -> dict[str, object] | None:
        external_tool = next(
            (tool for tool in prepared.external_custom_tools if tool.name == tool_name),
            None,
        )
        if external_tool is None:
            return None

        validation_error = validate_external_tool_arguments(
            external_tool.input_schema_json,
            args,
        )
        if validation_error is not None:
            error_message = (
                f"External tool {tool_name} arguments failed input schema validation: "
                f"{validation_error}"
            )
            failure_event = SessionTurnEvent(
                event_type="tool.call_failed",
                data={
                    "tool_call_id": tool_call_id,
                    "tool_name": tool_name,
                    "reason": "input_schema_validation_failed",
                    "error": error_message,
                    "arguments": args,
                },
            )
            all_events.append(failure_event)
            await self._activities.persist_runtime_events(
                session_id=session_id,
                message_id=message_id,
                events=(failure_event,),
            )
            return {
                "type": "tool_result",
                "call_id": tool_call_id_for_result,
                "result": external_tool_error_result(error_message),
                "is_error": True,
            }

        timeout_seconds = min(external_tool.timeout_seconds or 600, 3600)
        expires_at = workflow.now() + timedelta(seconds=timeout_seconds)
        request_event = SessionTurnEvent(
            event_type="tool.call_requested",
            data={
                "tool_call_id": tool_call_id,
                "tool_name": tool_name,
                "arguments": args,
                "input_schema": external_tool.input_schema_json,
                "output_schema": external_tool.output_schema_json,
                "expires_at": expires_at.isoformat().replace("+00:00", "Z"),
                "attempt": prepared.attempt,
            },
        )
        all_events.append(request_event)
        self._set_external_tool_result(None)
        await self._activities.persist_external_tool_request(
            session_id=session_id,
            message_id=message_id,
            events=(request_event,),
        )
        try:
            # Delivery retries are not cancelled if a matching signal arrives while
            # this activity is retrying. The webhook payload is idempotent, so late
            # duplicate deliveries are safe.
            await self._activities.deliver_tool_call_webhook(
                session_id=session_id,
                message_id=message_id,
                tool_call_id=tool_call_id,
            )
        except ActivityError as exc:
            await self._activities.record_webhook_delivery_failed(
                session_id=session_id,
                message_id=message_id,
                tool_call_id=tool_call_id,
                error=str(exc),
            )
        try:
            await workflow.wait_condition(
                lambda: (
                    self._shutdown_requested()
                    or self._has_matching_result(
                        session_id=session_id,
                        message_id=message_id,
                        tool_call_id=tool_call_id,
                    )
                ),
                timeout=timedelta(seconds=timeout_seconds),
            )
        except TimeoutError:
            timeout_message = f"External tool {tool_name} timed out."
            timeout_event = SessionTurnEvent(
                event_type="tool.call_failed",
                data={
                    "tool_call_id": tool_call_id,
                    "tool_name": tool_name,
                    "error": timeout_message,
                    "is_error": True,
                    "reason": "timeout",
                },
            )
            all_events.append(timeout_event)
            await self._activities.persist_runtime_events(
                session_id=session_id,
                message_id=message_id,
                events=(timeout_event,),
            )
            return {
                "type": "tool_result",
                "call_id": tool_call_id_for_result,
                "result": external_tool_error_result(timeout_message),
                "is_error": True,
            }
        if self._shutdown_requested():
            raise CancelledError("Runtime loop cancelled after shutdown")
        submitted = self._get_external_tool_result()
        if submitted is None:
            return None
        return {
            "type": "tool_result",
            "call_id": tool_call_id_for_result,
            "result": normalize_external_tool_result(submitted.result),
            "is_error": submitted.is_error,
        }

    def _has_matching_result(
        self,
        *,
        session_id: str,
        message_id: str,
        tool_call_id: str,
    ) -> bool:
        submitted = self._get_external_tool_result()
        return (
            submitted is not None
            and submitted.session_id == session_id
            and submitted.message_id == message_id
            and submitted.tool_call_id == tool_call_id
        )


class ManagedToolHandler:
    """Executes built-in and manifest-managed custom tools."""

    def __init__(self, activities: SessionWorkflowActivityClient) -> None:
        self._activities = activities

    async def handle(
        self,
        *,
        session_id: str,
        message_id: str,
        prepared: RuntimeTurnPrepared,
        tool_call_id: str,
        tool_call_id_for_result: str,
        tool_name: str,
        args: object,
        all_events: list[SessionTurnEvent],
    ) -> dict[str, object]:
        request_event = SessionTurnEvent(
            event_type="tool.call_requested",
            data={
                "tool_call_id": tool_call_id,
                "tool_name": tool_name,
                "arguments": args,
                "attempt": prepared.attempt,
            },
        )
        all_events.append(request_event)
        await self._activities.persist_runtime_events(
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
                request=RuntimeToolCallRequest(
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
                failure_event = SessionTurnEvent(
                    event_type="tool.call_failed",
                    data={
                        "tool_call_id": tool_call_id,
                        "tool_name": tool_name,
                        "error": error_message,
                        "is_error": True,
                        "reason": "activity_timeout",
                        "activity": error.get("activity"),
                    },
                )
                all_events.append(failure_event)
                await self._activities.persist_runtime_events(
                    session_id=session_id,
                    message_id=message_id,
                    events=(failure_event,),
                )
                completed = RuntimeCompletedToolCall(
                    tool_call_id=tool_call_id,
                    result=build_tool_error_result(error_message),
                    is_error=True,
                )
            if completed is None:
                raise
        return {
            "type": "tool_result",
            "call_id": tool_call_id_for_result,
            "result": completed.result,
            "is_error": completed.is_error,
        }


def managed_custom_tool_by_name(
    prepared: RuntimeTurnPrepared,
    tool_name: str,
) -> RuntimeManagedCustomTool | None:
    """Return the prepared managed custom tool matching ``tool_name``."""
    for tool in prepared.managed_custom_tools:
        if tool.name == tool_name:
            return tool
    return None


def managed_custom_tool_attempt_timeout(tool: RuntimeManagedCustomTool) -> timedelta:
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
) -> RuntimeCompletedToolCall | None:
    cause = exc.cause
    if not (
        isinstance(cause, ApplicationError)
        and cause.type == "ManagedCustomToolError"
        and cause.details
        and isinstance(cause.details[0], dict)
    ):
        return None

    details = cause.details[0]
    return RuntimeCompletedToolCall(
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
