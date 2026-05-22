"""Pi turn orchestration for the durable session workflow."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import (
    ActivityError,
    ApplicationError,
    CancelledError,
    ChildWorkflowError,
)

from agent_host.contracts import (
    ExternalToolResultSignal,
    PiProviderCallRequest,
    PiProviderCallResult,
    PiWorkflowSnapshotRef,
    PiSteppableAdvanceRequest,
    PiSteppableAdvanceResult,
    PiSteppableState,
    PiTurnPrepared,
    SessionTurnEvent,
    SessionTurnResult,
)
from agent_host.contracts.helpers.payload_fields import require_dict, require_string
from agent_host.contracts.helpers.pi_compaction import (
    AUTOMATIC_CONTEXT_COMPACTION_INSTRUCTIONS,
)
from app.workflow.activities.client import SessionWorkflowActivityClient
from app.workflow.activities.retry_policies import (
    llm_provider_retry_policy_from_json,
    llm_provider_schedule_to_close_timeout,
)
from app.workflow.activities.timeouts import PROVIDER_ACTIVITY_TIMEOUT
from app.workflow.turn.errors import extract_failure_error
from app.workflow.turn.handlers.tools import ExternalToolHandler, ManagedToolHandler
from app.workflow.turn.payloads import build_user_message, completed_turn_result


class PiTurnRunner:
    """Runs one claimed message through the Pi steppable loop."""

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
        self._managed_tools = ManagedToolHandler(activities)
        self._external_tools = ExternalToolHandler(
            activities=activities,
            shutdown_requested=shutdown_requested,
            get_external_tool_result=get_external_tool_result,
            set_external_tool_result=set_external_tool_result,
        )

    async def run(
        self,
        *,
        session_id: str,
        message_id: str,
    ) -> SessionTurnResult:
        """Run one Pi turn and convert boundary failures into turn results."""
        try:
            prepared = await self._activities.prepare_session_execution(
                session_id=session_id,
                message_id=message_id,
            )
        except (
            ActivityError,
            ApplicationError,
            CancelledError,
            ChildWorkflowError,
            TimeoutError,
            RuntimeError,
        ) as exc:
            return await self._failed_turn_result(
                exc=exc,
                session_id=session_id,
                message_id=message_id,
                rollback_snapshot_ref=None,
            )

        try:
            return await self._run_prepared(
                session_id=session_id,
                message_id=message_id,
                prepared=prepared,
            )
        except (
            ActivityError,
            ApplicationError,
            CancelledError,
            ChildWorkflowError,
            TimeoutError,
            RuntimeError,
        ) as exc:
            return await self._failed_turn_result(
                exc=exc,
                session_id=session_id,
                message_id=message_id,
                rollback_snapshot_ref=prepared.snapshot_ref,
            )

    async def _run_prepared(
        self,
        *,
        session_id: str,
        message_id: str,
        prepared: PiTurnPrepared,
    ) -> SessionTurnResult:
        await self._activities.provision_session_sandbox(
            session_id=session_id,
            message_id=message_id,
        )
        llm_provider_retry_policy = llm_provider_retry_policy_from_json(
            prepared.llm_retry_policy_json
        )
        llm_provider_activity_timeout = PROVIDER_ACTIVITY_TIMEOUT
        llm_provider_schedule_timeout = llm_provider_schedule_to_close_timeout(
            retry_policy=llm_provider_retry_policy,
            per_attempt_timeout=llm_provider_activity_timeout,
        )
        state = PiSteppableState(
            session_id=session_id,
            message_id=message_id,
            attempt=prepared.attempt,
            snapshot_ref=prepared.snapshot_ref,
        )
        next_input: dict[str, object] = {
            "type": "user_message",
            "message": build_user_message(prepared.message_parts),
        }
        all_events: list[SessionTurnEvent] = []
        context_overflow_recovery_attempted = False

        while not self._shutdown_requested():
            advanced = await self._advance_pi(
                state=state,
                session_id=session_id,
                message_id=message_id,
                input_json=next_input,
                all_events=all_events,
            )
            state = advanced.state

            action = advanced.next_action_json
            action_type = action.get("type")
            if action_type == "call_llm":
                provider_result = await self._run_provider_call(
                    session_id=session_id,
                    message_id=message_id,
                    action=action,
                    start_to_close_timeout=llm_provider_activity_timeout,
                    schedule_to_close_timeout=llm_provider_schedule_timeout,
                    retry_policy=llm_provider_retry_policy,
                )
                if (
                    provider_result.context_overflow
                    and not context_overflow_recovery_attempted
                ):
                    context_overflow_recovery_attempted = True
                    next_input = {
                        "type": "manual_compact",
                        "instructions": AUTOMATIC_CONTEXT_COMPACTION_INSTRUCTIONS,
                    }
                else:
                    next_input = {
                        "type": "llm_result",
                        "callId": require_string(action, "callId"),
                        "message": provider_result.message_json,
                    }
                continue

            if action_type == "call_tool":
                call_id = require_string(action, "callId")
                tool_call_id = require_string(action, "toolCallId")
                tool_name = require_string(action, "tool")
                args = action.get("input")

                if self._external_tools.can_handle(prepared, tool_name):
                    external_next_input = await self._external_tools.handle(
                        session_id=session_id,
                        message_id=message_id,
                        prepared=prepared,
                        tool_call_id=tool_call_id,
                        tool_call_id_for_result=call_id,
                        tool_name=tool_name,
                        args=args,
                        all_events=all_events,
                    )
                    if external_next_input is not None:
                        next_input = external_next_input
                    continue

                next_input = await self._managed_tools.handle(
                    session_id=session_id,
                    message_id=message_id,
                    prepared=prepared,
                    tool_call_id=tool_call_id,
                    tool_call_id_for_result=call_id,
                    tool_name=tool_name,
                    args=args,
                    all_events=all_events,
                )
                continue

            if action_type == "wait_for_user":
                return completed_turn_result(all_events)

            if action_type == "error":
                return SessionTurnResult(
                    status="failed",
                    output={"error": action.get("error") or {"message": "Pi failed."}},
                    rollback_snapshot_ref=prepared.snapshot_ref,
                )

            raise RuntimeError(f"Unsupported Pi steppable action {action_type!r}.")

        raise CancelledError("Pi steppable loop cancelled after shutdown")

    async def _advance_pi(
        self,
        *,
        state: PiSteppableState,
        session_id: str,
        message_id: str,
        input_json: dict[str, object],
        all_events: list[SessionTurnEvent],
    ) -> PiSteppableAdvanceResult:
        advanced = await self._activities.advance_pi_steppable(
            PiSteppableAdvanceRequest(state=state, input_json=input_json)
        )
        all_events.extend(advanced.events)
        await self._activities.persist_pi_progress(
            session_id=session_id,
            message_id=message_id,
            snapshot_ref=advanced.state.snapshot_ref,
            events=advanced.events,
        )
        return advanced

    async def _run_provider_call(
        self,
        *,
        session_id: str,
        message_id: str,
        action: dict[str, object],
        schedule_to_close_timeout: timedelta,
        retry_policy: RetryPolicy,
        start_to_close_timeout: timedelta,
    ) -> PiProviderCallResult:
        request = action.get("request")
        if not isinstance(request, dict):
            raise RuntimeError("Pi call_llm action is missing request.")
        provider_result = await self._activities.run_provider_call(
            session_id=session_id,
            message_id=message_id,
            request=_provider_call_request_from_action_request(request),
            retry_policy=retry_policy,
            start_to_close_timeout=start_to_close_timeout,
            schedule_to_close_timeout=schedule_to_close_timeout,
        )
        if provider_result.cost_json is not None:
            await self._activities.record_provider_cost(
                session_id=session_id,
                message_id=message_id,
                cost=provider_result.cost_json,
            )
        if provider_result.message_json is None:
            raise RuntimeError("Pi provider call returned no assistant message.")
        return provider_result

    async def _failed_turn_result(
        self,
        *,
        exc: BaseException,
        session_id: str,
        message_id: str,
        rollback_snapshot_ref: PiWorkflowSnapshotRef | None,
    ) -> SessionTurnResult:
        error_payload = extract_failure_error(exc)
        workflow.logger.exception(
            "session_workflow_turn_failed",
            extra={
                "session_id": session_id,
                "message_id": message_id,
                "error_type": error_payload.get("type"),
                "error_activity": error_payload.get("activity"),
            },
        )
        await self._suspend_session_sandbox_if_present(session_id)
        return SessionTurnResult(
            status="failed",
            output={"error": error_payload},
            rollback_snapshot_ref=rollback_snapshot_ref,
        )

    async def _suspend_session_sandbox_if_present(self, session_id: str) -> None:
        try:
            await self._activities.suspend_session_sandbox_if_present(session_id)
        except Exception:
            # Cleanup path - don't mask the original failure that triggered
            # suspension, but surface the sandbox leak in logs + metrics.
            workflow.logger.exception(
                "session_sandbox_suspend_failed",
                extra={"session_id": session_id},
            )


def _provider_call_request_from_action_request(
    request: dict[str, object],
) -> PiProviderCallRequest:
    if request.get("storedByRef") is True:
        bucket = request.get("bucket")
        if bucket is not None and not isinstance(bucket, str):
            raise RuntimeError("Provider request ref bucket must be a string.")
        schema_version = request.get("schemaVersion", 1)
        if not isinstance(schema_version, int):
            raise RuntimeError("Provider request ref schemaVersion must be an integer.")
        return PiProviderCallRequest(
            kind="provider",
            request_ref=PiWorkflowSnapshotRef(
                object_key=require_string(request, "objectKey"),
                bucket=bucket,
                schema_version=schema_version,
            ),
        )
    return PiProviderCallRequest(
        kind="provider",
        model_json=require_dict(request, "model"),
        context_json=require_dict(request, "context"),
        options_json=require_dict(request, "options"),
    )
