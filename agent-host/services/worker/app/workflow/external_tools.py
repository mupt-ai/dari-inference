"""Caller-executed external custom tool handling for the session workflow."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta

from temporalio import workflow
from temporalio.exceptions import ActivityError, CancelledError

from agent_host.contracts import (
    ExternalToolResultSignal,
    PiTurnPrepared,
    SessionTurnEvent,
)
from agent_host.contracts.external_custom_tools import (
    external_tool_error_result,
    normalize_external_tool_result,
    validate_external_tool_arguments,
)
from app.workflow.activity_client import SessionWorkflowActivityClient
from app.workflow.events import (
    external_tool_requested_event,
    external_tool_timeout_event,
    external_tool_validation_failed_event,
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
    def can_handle(prepared: PiTurnPrepared, tool_name: str) -> bool:
        """Return whether ``tool_name`` is a caller-executed external tool."""
        return any(tool.name == tool_name for tool in prepared.external_custom_tools)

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
            failure_event = external_tool_validation_failed_event(
                tool_call_id=tool_call_id,
                tool_name=tool_name,
                error_message=error_message,
                arguments=args,
            )
            all_events.append(failure_event)
            await self._activities.persist_pi_events(
                session_id=session_id,
                message_id=message_id,
                events=(failure_event,),
            )
            return {
                "type": "tool_result",
                "callId": tool_call_id_for_result,
                "result": external_tool_error_result(error_message),
                "isError": True,
            }

        timeout_seconds = min(external_tool.timeout_seconds or 600, 3600)
        expires_at = workflow.now() + timedelta(seconds=timeout_seconds)
        request_event = external_tool_requested_event(
            tool_call_id=tool_call_id,
            tool_name=tool_name,
            arguments=args,
            input_schema=external_tool.input_schema_json,
            output_schema=external_tool.output_schema_json,
            expires_at=expires_at.isoformat().replace("+00:00", "Z"),
            attempt=prepared.attempt,
        )
        all_events.append(request_event)
        self._set_external_tool_result(None)
        await self._activities.persist_external_tool_request(
            session_id=session_id,
            message_id=message_id,
            events=(request_event,),
        )
        try:
            # Simple v1: delivery retries are not cancelled if a matching
            # tool.result_submitted signal arrives while this activity is retrying.
            # The webhook payload is idempotent, so late duplicate deliveries are safe.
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
            timeout_event = external_tool_timeout_event(
                tool_call_id=tool_call_id,
                tool_name=tool_name,
                error_message=timeout_message,
            )
            all_events.append(timeout_event)
            await self._activities.persist_pi_events(
                session_id=session_id,
                message_id=message_id,
                events=(timeout_event,),
            )
            return {
                "type": "tool_result",
                "callId": tool_call_id_for_result,
                "result": external_tool_error_result(timeout_message),
                "isError": True,
            }
        if self._shutdown_requested():
            raise CancelledError("PI steppable loop cancelled after shutdown")
        submitted = self._get_external_tool_result()
        if submitted is None:
            return None
        return {
            "type": "tool_result",
            "callId": tool_call_id_for_result,
            "result": normalize_external_tool_result(submitted.result),
            "isError": submitted.is_error,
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
