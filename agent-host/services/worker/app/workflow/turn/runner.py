"""PI turn orchestration for the durable session workflow."""

from __future__ import annotations

from collections.abc import Callable

from temporalio import workflow
from temporalio.exceptions import (
    ActivityError,
    ApplicationError,
    CancelledError,
    ChildWorkflowError,
)

from agent_host.contracts import (
    ExternalToolResultSignal,
    PiSteppableAdvanceRequest,
    PiSteppableState,
    SessionTurnEvent,
    SessionTurnResult,
)
from app.workflow.activities.client import SessionWorkflowActivityClient
from app.workflow.activities.retry_policies import (
    llm_provider_retry_policy_from_json,
    llm_provider_schedule_to_close_timeout,
)
from app.workflow.activities.timeouts import PROVIDER_ACTIVITY_TIMEOUT
from app.workflow.turn.actions import (
    CallLlmAction,
    CallToolAction,
    ErrorAction,
    WaitForUserAction,
    parse_pi_action,
)
from app.workflow.turn.errors import extract_failure_error
from app.workflow.turn.handlers.provider import ProviderCallHandler
from app.workflow.turn.handlers.tools import ExternalToolHandler, ManagedToolHandler
from app.workflow.turn.payloads import build_user_message, completed_turn_result


class PiTurnRunner:
    """Runs one claimed message through the PI steppable loop."""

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
        self._provider_calls = ProviderCallHandler(activities)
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
        """Run one PI turn and convert boundary failures into turn results."""
        try:
            return await self._run(session_id=session_id, message_id=message_id)
        except (
            ActivityError,
            ApplicationError,
            CancelledError,
            ChildWorkflowError,
            TimeoutError,
            RuntimeError,
        ) as exc:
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
            )

    async def _run(
        self,
        *,
        session_id: str,
        message_id: str,
    ) -> SessionTurnResult:
        prepared = await self._activities.prepare_session_execution(
            session_id=session_id,
            message_id=message_id,
        )
        await self._activities.provision_session_sandbox(
            session_id=session_id,
            message_id=message_id,
        )
        llm_provider_retry_policy = llm_provider_retry_policy_from_json(
            prepared.llm_retry_policy_json
        )
        llm_provider_schedule_timeout = llm_provider_schedule_to_close_timeout(
            retry_policy=llm_provider_retry_policy,
            per_attempt_timeout=PROVIDER_ACTIVITY_TIMEOUT,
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

        while not self._shutdown_requested():
            advanced = await self._activities.advance_pi_steppable(
                PiSteppableAdvanceRequest(state=state, input_json=next_input)
            )
            state = advanced.state
            all_events.extend(advanced.events)
            await self._activities.persist_pi_progress(
                session_id=session_id,
                message_id=message_id,
                snapshot_ref=state.snapshot_ref,
                events=advanced.events,
            )

            action = parse_pi_action(advanced.next_action_json)
            if isinstance(action, CallLlmAction):
                next_input = await self._provider_calls.handle(
                    session_id=session_id,
                    message_id=message_id,
                    action=action.raw,
                    retry_policy=llm_provider_retry_policy,
                    schedule_to_close_timeout=llm_provider_schedule_timeout,
                )
                continue

            if isinstance(action, CallToolAction):
                if self._external_tools.can_handle(prepared, action.tool_name):
                    external_next_input = await self._external_tools.handle(
                        session_id=session_id,
                        message_id=message_id,
                        prepared=prepared,
                        tool_call_id=action.tool_call_id,
                        tool_call_id_for_result=action.call_id,
                        tool_name=action.tool_name,
                        args=action.arguments,
                        all_events=all_events,
                    )
                    if external_next_input is not None:
                        next_input = external_next_input
                    continue

                next_input = await self._managed_tools.handle(
                    session_id=session_id,
                    message_id=message_id,
                    prepared=prepared,
                    tool_call_id=action.tool_call_id,
                    tool_call_id_for_result=action.call_id,
                    tool_name=action.tool_name,
                    args=action.arguments,
                    all_events=all_events,
                )
                continue

            if isinstance(action, WaitForUserAction):
                return completed_turn_result(all_events)

            if isinstance(action, ErrorAction):
                return SessionTurnResult(
                    status="failed",
                    output={
                        "error": action.raw.get("error") or {"message": "PI failed."}
                    },
                )

        raise CancelledError("PI steppable loop cancelled after shutdown")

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
