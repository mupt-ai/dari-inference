"""Temporal workflow for durable session ownership and queued turn draining."""

from __future__ import annotations

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import (
    ActivityError,
    ApplicationError,
    CancelledError,
    ChildWorkflowError,
    TimeoutError as TemporalTimeoutError,
)

from app.workflow.actions import DEFAULT_CONTINUE_AS_NEW_AFTER_MESSAGES
from app.workflow.retry_policies import (
    DB_ACTIVITY_RETRY_POLICY,
    SANDBOX_LIFECYCLE_ACTIVITY_RETRY_POLICY,
    SINGLE_ATTEMPT_ACTIVITY_RETRY_POLICY,
    llm_provider_retry_policy_from_json,
    llm_provider_schedule_to_close_timeout,
    managed_custom_tool_retry_policy,
    managed_custom_tool_schedule_to_close_timeout,
)
from app.workflow.timeouts import (
    CLAIM_ACTIVITY_TIMEOUT,
    CLAIM_SCHEDULE_TIMEOUT,
    PERSIST_ACTIVITY_TIMEOUT,
    PERSIST_SCHEDULE_TIMEOUT,
    PI_ACTIVITY_TIMEOUT,
    PI_SCHEDULE_TIMEOUT,
    PREPARE_ACTIVITY_TIMEOUT,
    PREPARE_SCHEDULE_TIMEOUT,
    PROVIDER_ACTIVITY_TIMEOUT,
    TOOL_ACTIVITY_TIMEOUT,
    TOOL_SCHEDULE_TIMEOUT,
)

with workflow.unsafe.imports_passed_through():
    from agent_host.application import (
        SESSION_WORKFLOW_EXTERNAL_TOOL_RESULT_SIGNAL,
        SESSION_WORKFLOW_NAME,
        SESSION_WORKFLOW_SHUTDOWN_SIGNAL,
        SESSION_WORKFLOW_STATE_QUERY,
        SESSION_WORKFLOW_WAKE_SIGNAL,
    )
    from agent_host.contracts import (
        ClaimedQueuedMessage,
        DEFAULT_SESSION_IDLE_TIMEOUT_SECONDS,
        ExternalToolResultSignal,
        PiCompletedToolCall,
        PiTurnPrepared,
        PiManagedCustomTool,
        PiManagedSkill,
        PiProviderCallRequest,
        PiProviderCallResult,
        PiSteppableAdvanceRequest,
        PiSteppableAdvanceResult,
        PiSteppableState,
        PiToolExecutionRequest,
        PiWorkflowSnapshotRef,
        SessionTurnEvent,
        SessionTurnResult,
        SessionWorkflowInput,
        SessionWorkflowState,
        SessionWorkflowWakeSignal,
    )
    from agent_host.contracts.external_custom_tools import (
        external_tool_by_name,
        external_tool_error_result,
        normalize_external_tool_result,
        validate_external_tool_arguments,
    )
    from agent_host.contracts.payload_helpers import require_dict, require_string
    from app.activity_names import (
        CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
        COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME,
        DELIVER_TOOL_CALL_WEBHOOK_ACTIVITY_NAME,
        PERSIST_EXTERNAL_TOOL_REQUEST_ACTIVITY_NAME,
        PERSIST_PI_EVENTS_ACTIVITY_NAME,
        PERSIST_PI_PROGRESS_ACTIVITY_NAME,
        PI_STEPPABLE_ADVANCE_ACTIVITY_NAME,
        PREPARE_SESSION_EXECUTION_ACTIVITY_NAME,
        PROVISION_SESSION_SANDBOX_ACTIVITY_NAME,
        RECORD_PROVIDER_COST_ACTIVITY_NAME,
        RECORD_WEBHOOK_DELIVERY_FAILED_ACTIVITY_NAME,
        RUN_PROVIDER_CALL_ACTIVITY_NAME,
        RUN_TOOL_CALL_ACTIVITY_NAME,
        SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME,
    )

_TEMPORAL_TYPE_HINT_IMPORTS = (
    ExternalToolResultSignal,
    PiCompletedToolCall,
    PiTurnPrepared,
    PiManagedCustomTool,
    PiManagedSkill,
    PiProviderCallRequest,
    PiProviderCallResult,
    PiSteppableAdvanceRequest,
    PiSteppableAdvanceResult,
    PiSteppableState,
    PiToolExecutionRequest,
    PiWorkflowSnapshotRef,
)


CONTINUE_AS_NEW_PATCH_ID = "session_workflow_continue_as_new"
TOOL_ACTIVITY_FAILURE_AS_RESULT_PATCH_ID = (
    "session_workflow_tool_activity_failure_as_result"
)
WEBHOOK_DELIVERY_RETRY_POLICY = RetryPolicy(
    initial_interval=timedelta(seconds=2),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(seconds=30),
    maximum_attempts=5,
)
WEBHOOK_DELIVERY_ACTIVITY_TIMEOUT = timedelta(seconds=15)
WEBHOOK_DELIVERY_SCHEDULE_TIMEOUT = timedelta(minutes=2)


def _is_non_retryable_failure(exc: BaseException) -> bool:
    """True iff the cause chain contains ``ApplicationError(non_retryable=True)``."""
    current: BaseException | None = exc
    while current is not None:
        if isinstance(current, ApplicationError) and current.non_retryable:
            return True
        current = current.__cause__
    return False


def _is_temporal_timeout_failure(exc: BaseException) -> bool:
    """True iff the cause chain contains a Temporal timeout failure."""
    current: BaseException | None = exc
    while current is not None:
        if isinstance(current, TemporalTimeoutError):
            return True
        current = current.__cause__
    return False


def _build_user_message(message_parts: list[dict]) -> dict[str, object]:
    content: list[dict[str, object]] = []
    for part in message_parts:
        kind = part.get("type")
        if kind == "text":
            text = part.get("text")
            if isinstance(text, str) and text:
                content.append({"type": "text", "text": text})
        elif kind == "file":
            content.append(
                {"type": "text", "text": _attachment_reference(part, "file")}
            )
        elif kind == "image":
            content.append(
                {"type": "text", "text": _attachment_reference(part, "image")}
            )
            image = {
                "type": "image",
                "mimeType": part.get("mimeType") or part.get("content_type"),
                "bucket": part.get("bucket"),
                "storageKey": part.get("storage_key") or part.get("storageKey"),
                "fileId": part.get("file_id"),
            }
            content.append(
                {key: value for key, value in image.items() if value is not None}
            )
    if not content:
        content.append({"type": "text", "text": ""})
    return {"role": "user", "content": content}


def _attachment_reference(part: dict, kind: str) -> str:
    lines = [
        "Attached image available in the workspace."
        if kind == "image"
        else "Attached file available in the workspace.",
        f"file_id: {part.get('file_id')}",
        f"filename: {part.get('filename')}",
        f"workspace_path: {part.get('workspace_path')}",
    ]
    if part.get("content_type"):
        lines.append(f"content_type: {part.get('content_type')}")
    if isinstance(part.get("size_bytes"), int):
        lines.append(f"size_bytes: {part.get('size_bytes')}")
    if kind == "image":
        lines.append("This image is also included as native image input.")
    return "\n".join(lines)


def _completed_turn_result(events: list[SessionTurnEvent]) -> SessionTurnResult:
    messages = _extract_agent_end_messages(events)
    parts = _extract_turn_output_parts(messages)
    return SessionTurnResult(
        status="completed",
        output={"parts": parts},
    )


def _extract_agent_end_messages(events: list[SessionTurnEvent]) -> list[object]:
    for event in reversed(events):
        if event.event_type == "pi.agent_end":
            messages = event.data.get("messages")
            return messages if isinstance(messages, list) else []
    return []


def _extract_turn_output_parts(messages: list[object]) -> list[dict[str, object]]:
    parts: list[dict[str, object]] = []
    for message in messages:
        if not isinstance(message, dict):
            continue
        if message.get("role") == "assistant" and isinstance(
            message.get("content"), list
        ):
            for item in message["content"]:
                if (
                    isinstance(item, dict)
                    and item.get("type") == "text"
                    and isinstance(item.get("text"), str)
                ):
                    parts.append({"type": "text", "text": item["text"]})
        if message.get("role") == "toolResult":
            parts.append(
                {
                    "type": "tool_result",
                    "tool_call_id": message.get("toolCallId"),
                    "tool_name": message.get("toolName"),
                    "content": message.get("content"),
                    "is_error": bool(message.get("isError")),
                }
            )
    return parts


def _build_tool_error_result(message: str) -> dict[str, object]:
    truncated = message[:2000]
    return {
        "content": [{"type": "text", "text": truncated}],
        "details": {"error": truncated},
    }


def _tool_activity_failure_message(
    *,
    tool_name: str,
    error: dict[str, object],
) -> str:
    message = error.get("message")
    if not isinstance(message, str) or not message:
        message = "Tool activity failed."
    return f"Tool {tool_name} failed: {message}"


def _extract_failure_error(exc: BaseException) -> dict[str, object]:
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


def _managed_custom_tool_by_name(
    prepared: PiTurnPrepared,
    tool_name: str,
) -> PiManagedCustomTool | None:
    for tool in prepared.managed_custom_tools:
        if tool.name == tool_name:
            return tool
    return None


def _managed_custom_tool_attempt_timeout(tool: PiManagedCustomTool) -> timedelta:
    requested = (
        timedelta(seconds=tool.timeout_seconds + 2)
        if tool.timeout_seconds
        else TOOL_ACTIVITY_TIMEOUT
    )
    return min(requested, TOOL_ACTIVITY_TIMEOUT)


# Workflow versioning rule:
# Every behavioral change that alters the sequence of activities, commands,
# signals, or state transitions MUST be gated behind workflow.patched(...)
# with a new patch id. Purely additive changes (new signals, new query fields)
# do not need a patch. When all runs older than a patch have completed, call
# workflow.deprecate_patch(patch_id) and then remove the guard.


@workflow.defn(name=SESSION_WORKFLOW_NAME)
class SessionWorkflow:
    """One durable workflow that owns one session's queued execution."""

    def __init__(self) -> None:
        self._session_id: str | None = None
        self._activity_task_queue: str | None = None
        self._wake_count = 0
        self._shutdown_requested = False
        self._current_message_id: str | None = None
        self._processed_message_count = 0
        self._external_tool_result: ExternalToolResultSignal | None = None

    @workflow.signal(name=SESSION_WORKFLOW_EXTERNAL_TOOL_RESULT_SIGNAL)
    def external_tool_result(self, signal: ExternalToolResultSignal) -> None:
        """Receive a caller-executed tool result for the current wait boundary."""
        self._external_tool_result = signal

    @workflow.signal(name=SESSION_WORKFLOW_WAKE_SIGNAL)
    def wake(self, signal: SessionWorkflowWakeSignal) -> None:
        """Record that new work has arrived for this workflow."""
        del signal
        self._wake_count += 1

    @workflow.signal(name=SESSION_WORKFLOW_SHUTDOWN_SIGNAL)
    def shutdown(self) -> None:
        """Terminate the workflow immediately after the current task boundary."""
        self._shutdown_requested = True

    @workflow.query(name=SESSION_WORKFLOW_STATE_QUERY)
    def get_state(self) -> SessionWorkflowState:
        """Expose current workflow state for tests and observability."""
        return SessionWorkflowState(
            session_id=self._session_id,
            wake_count=self._wake_count,
            shutdown_requested=self._shutdown_requested,
            current_message_id=self._current_message_id,
            processed_message_count=self._processed_message_count,
        )

    @workflow.run
    async def run(self, input: SessionWorkflowInput) -> str:
        """Drain queued messages on wake, then return to idle waiting."""
        self._session_id = input.session_id
        self._activity_task_queue = input.activity_task_queue or "dari-sessions"
        idle_timeout_seconds = (
            input.idle_timeout_seconds or DEFAULT_SESSION_IDLE_TIMEOUT_SECONDS
        )
        idle_timeout = timedelta(seconds=idle_timeout_seconds)
        continue_as_new_after_messages = (
            input.continue_as_new_after_messages
            or DEFAULT_CONTINUE_AS_NEW_AFTER_MESSAGES
        )
        observed_wake_count = self._wake_count
        if observed_wake_count > 0:
            observed_wake_count -= 1

        while True:
            if self._shutdown_requested:
                await self._suspend_session_sandbox_if_present()
                return "shutdown"

            if self._wake_count == observed_wake_count:
                try:
                    await workflow.wait_condition(
                        lambda: (
                            self._shutdown_requested
                            or self._wake_count != observed_wake_count
                        ),
                        timeout=idle_timeout,
                    )
                except TimeoutError:
                    await self._suspend_session_sandbox_if_present()
                    return "idle_timeout"

                if self._shutdown_requested:
                    await self._suspend_session_sandbox_if_present()
                    return "shutdown"

            observed_wake_count = self._wake_count
            await self._drain_queued_messages()

            if (
                workflow.patched(CONTINUE_AS_NEW_PATCH_ID)
                and self._processed_message_count >= continue_as_new_after_messages
            ):
                workflow.continue_as_new(
                    SessionWorkflowInput(
                        session_id=self._session_id,
                        idle_timeout_seconds=idle_timeout_seconds,
                        continue_as_new_after_messages=(continue_as_new_after_messages),
                        activity_task_queue=self._activity_task_queue,
                    )
                )

    async def _drain_queued_messages(self) -> None:
        assert self._session_id is not None

        while not self._shutdown_requested:
            message = await workflow.execute_activity(
                CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
                self._session_id,
                result_type=ClaimedQueuedMessage,
                start_to_close_timeout=CLAIM_ACTIVITY_TIMEOUT,
                schedule_to_close_timeout=CLAIM_SCHEDULE_TIMEOUT,
                retry_policy=DB_ACTIVITY_RETRY_POLICY,
            )
            if message is None:
                await self._suspend_session_sandbox_if_present()
                return

            self._current_message_id = message.message_id
            result = await self._run_pi_turn(
                session_id=message.session_id,
                message_id=message.message_id,
            )
            try:
                await workflow.execute_activity(
                    COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME,
                    args=[message.session_id, message.message_id, result],
                    start_to_close_timeout=CLAIM_ACTIVITY_TIMEOUT,
                    schedule_to_close_timeout=CLAIM_SCHEDULE_TIMEOUT,
                    retry_policy=DB_ACTIVITY_RETRY_POLICY,
                )
            except (ActivityError, ApplicationError) as exc:
                if not _is_non_retryable_failure(exc):
                    raise
                # Session/message state was torn down under us (e.g. the user
                # deleted the session mid-run). Drop the message and let the
                # drain loop continue; subsequent claims will return None.
                workflow.logger.warning(
                    "complete_processed_message_user_error",
                    extra={
                        "session_id": message.session_id,
                        "message_id": message.message_id,
                        "error": _extract_failure_error(exc),
                    },
                )
            self._processed_message_count += 1
            self._current_message_id = None

    async def _run_pi_turn(
        self,
        *,
        session_id: str,
        message_id: str,
    ) -> SessionTurnResult:
        try:
            prepared = await workflow.execute_activity(
                PREPARE_SESSION_EXECUTION_ACTIVITY_NAME,
                args=[session_id, message_id],
                result_type=PiTurnPrepared,
                start_to_close_timeout=PREPARE_ACTIVITY_TIMEOUT,
                schedule_to_close_timeout=PREPARE_SCHEDULE_TIMEOUT,
                retry_policy=DB_ACTIVITY_RETRY_POLICY,
            )
            await workflow.execute_activity(
                PROVISION_SESSION_SANDBOX_ACTIVITY_NAME,
                args=[session_id, message_id],
                start_to_close_timeout=PI_ACTIVITY_TIMEOUT,
                schedule_to_close_timeout=PI_SCHEDULE_TIMEOUT,
                retry_policy=SANDBOX_LIFECYCLE_ACTIVITY_RETRY_POLICY,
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
                "message": _build_user_message(prepared.message_parts),
            }
            all_events: list[SessionTurnEvent] = []

            while not self._shutdown_requested:
                advanced = await self._advance_pi_steppable(state, next_input)
                state = advanced.state
                all_events.extend(advanced.events)
                await workflow.execute_activity(
                    PERSIST_PI_PROGRESS_ACTIVITY_NAME,
                    args=[session_id, message_id, state.snapshot_ref, advanced.events],
                    start_to_close_timeout=PERSIST_ACTIVITY_TIMEOUT,
                    schedule_to_close_timeout=PERSIST_SCHEDULE_TIMEOUT,
                    retry_policy=DB_ACTIVITY_RETRY_POLICY,
                )
                action = advanced.next_action_json
                action_type = action.get("type")

                if action_type == "call_llm":
                    provider_result = await self._run_provider_call(
                        session_id=session_id,
                        message_id=message_id,
                        action=action,
                        retry_policy=llm_provider_retry_policy,
                        schedule_to_close_timeout=llm_provider_schedule_timeout,
                    )
                    if provider_result.cost_json is not None:
                        await workflow.execute_activity(
                            RECORD_PROVIDER_COST_ACTIVITY_NAME,
                            args=[session_id, message_id, provider_result.cost_json],
                            start_to_close_timeout=PERSIST_ACTIVITY_TIMEOUT,
                            schedule_to_close_timeout=PERSIST_SCHEDULE_TIMEOUT,
                            retry_policy=DB_ACTIVITY_RETRY_POLICY,
                        )
                    if provider_result.message_json is None:
                        raise RuntimeError(
                            "PI provider call returned no assistant message."
                        )
                    next_input = {
                        "type": "llm_result",
                        "callId": require_string(action, "callId"),
                        "message": provider_result.message_json,
                    }
                    continue

                if action_type == "call_tool":
                    tool_call_id = require_string(action, "toolCallId")
                    tool_call_id_for_result = require_string(action, "callId")
                    tool_name = require_string(action, "tool")
                    external_tool = external_tool_by_name(prepared, tool_name)
                    if external_tool is not None:
                        args = action.get("input")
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
                            await workflow.execute_activity(
                                PERSIST_PI_EVENTS_ACTIVITY_NAME,
                                args=[session_id, message_id, (failure_event,)],
                                start_to_close_timeout=PERSIST_ACTIVITY_TIMEOUT,
                                schedule_to_close_timeout=PERSIST_SCHEDULE_TIMEOUT,
                                retry_policy=DB_ACTIVITY_RETRY_POLICY,
                            )
                            next_input = {
                                "type": "tool_result",
                                "callId": tool_call_id_for_result,
                                "result": external_tool_error_result(error_message),
                                "isError": True,
                            }
                            continue

                        timeout_seconds = min(
                            external_tool.timeout_seconds or 600, 3600
                        )
                        expires_at = workflow.now() + timedelta(seconds=timeout_seconds)
                        request_event = SessionTurnEvent(
                            event_type="tool.call_requested",
                            data={
                                "tool_call_id": tool_call_id,
                                "tool_name": tool_name,
                                "arguments": args,
                                "input_schema": external_tool.input_schema_json,
                                "output_schema": external_tool.output_schema_json,
                                "expires_at": expires_at.isoformat().replace(
                                    "+00:00", "Z"
                                ),
                                "attempt": prepared.attempt,
                            },
                        )
                        all_events.append(request_event)
                        self._external_tool_result = None
                        await workflow.execute_activity(
                            PERSIST_EXTERNAL_TOOL_REQUEST_ACTIVITY_NAME,
                            args=[session_id, message_id, (request_event,)],
                            start_to_close_timeout=PERSIST_ACTIVITY_TIMEOUT,
                            schedule_to_close_timeout=PERSIST_SCHEDULE_TIMEOUT,
                            retry_policy=DB_ACTIVITY_RETRY_POLICY,
                        )
                        try:
                            # Simple v1: delivery retries are not cancelled if a
                            # matching tool.result_submitted signal arrives while this activity
                            # is retrying. The webhook payload is idempotent, so late
                            # duplicate deliveries are safe. If this becomes noisy,
                            # race delivery against the signal in a cancellation scope.
                            await workflow.execute_activity(
                                DELIVER_TOOL_CALL_WEBHOOK_ACTIVITY_NAME,
                                args=[session_id, message_id, tool_call_id],
                                start_to_close_timeout=WEBHOOK_DELIVERY_ACTIVITY_TIMEOUT,
                                schedule_to_close_timeout=WEBHOOK_DELIVERY_SCHEDULE_TIMEOUT,
                                retry_policy=WEBHOOK_DELIVERY_RETRY_POLICY,
                            )
                        except ActivityError as exc:
                            await workflow.execute_activity(
                                RECORD_WEBHOOK_DELIVERY_FAILED_ACTIVITY_NAME,
                                args=[session_id, message_id, tool_call_id, str(exc)],
                                start_to_close_timeout=PERSIST_ACTIVITY_TIMEOUT,
                                schedule_to_close_timeout=PERSIST_SCHEDULE_TIMEOUT,
                                retry_policy=DB_ACTIVITY_RETRY_POLICY,
                            )
                        try:
                            await workflow.wait_condition(
                                lambda: (
                                    self._shutdown_requested
                                    or (
                                        self._external_tool_result is not None
                                        and self._external_tool_result.session_id
                                        == session_id
                                        and self._external_tool_result.message_id
                                        == message_id
                                        and self._external_tool_result.tool_call_id
                                        == tool_call_id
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
                            await workflow.execute_activity(
                                PERSIST_PI_EVENTS_ACTIVITY_NAME,
                                args=[session_id, message_id, (timeout_event,)],
                                start_to_close_timeout=PERSIST_ACTIVITY_TIMEOUT,
                                schedule_to_close_timeout=PERSIST_SCHEDULE_TIMEOUT,
                                retry_policy=DB_ACTIVITY_RETRY_POLICY,
                            )
                            next_input = {
                                "type": "tool_result",
                                "callId": tool_call_id_for_result,
                                "result": external_tool_error_result(timeout_message),
                                "isError": True,
                            }
                            continue
                        if self._shutdown_requested:
                            break
                        submitted = self._external_tool_result
                        if submitted is None:
                            continue
                        next_input = {
                            "type": "tool_result",
                            "callId": tool_call_id_for_result,
                            "result": normalize_external_tool_result(submitted.result),
                            "isError": submitted.is_error,
                        }
                        continue

                    args = action.get("input")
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
                    await workflow.execute_activity(
                        PERSIST_PI_EVENTS_ACTIVITY_NAME,
                        args=[session_id, message_id, (request_event,)],
                        start_to_close_timeout=PERSIST_ACTIVITY_TIMEOUT,
                        schedule_to_close_timeout=PERSIST_SCHEDULE_TIMEOUT,
                        retry_policy=DB_ACTIVITY_RETRY_POLICY,
                    )

                    managed_custom_tool = _managed_custom_tool_by_name(
                        prepared, tool_name
                    )
                    if managed_custom_tool is None:
                        tool_retry_policy = SINGLE_ATTEMPT_ACTIVITY_RETRY_POLICY
                        per_attempt_timeout = TOOL_ACTIVITY_TIMEOUT
                        schedule_timeout = TOOL_SCHEDULE_TIMEOUT
                    else:
                        tool_retry_policy = managed_custom_tool_retry_policy(
                            managed_custom_tool
                        )
                        per_attempt_timeout = _managed_custom_tool_attempt_timeout(
                            managed_custom_tool
                        )
                        schedule_timeout = (
                            managed_custom_tool_schedule_to_close_timeout(
                                retry_policy=tool_retry_policy,
                                per_attempt_timeout=per_attempt_timeout,
                            )
                        )
                    try:
                        completed = await workflow.execute_activity(
                            RUN_TOOL_CALL_ACTIVITY_NAME,
                            args=[
                                session_id,
                                message_id,
                                PiToolExecutionRequest(
                                    tool_call_id=tool_call_id,
                                    tool_name=tool_name,
                                    raw_arguments=args,
                                    args=args,
                                ),
                            ],
                            result_type=PiCompletedToolCall,
                            start_to_close_timeout=per_attempt_timeout,
                            schedule_to_close_timeout=schedule_timeout,
                            retry_policy=tool_retry_policy,
                        )
                    except ActivityError as exc:
                        cause = exc.cause
                        if (
                            isinstance(cause, ApplicationError)
                            and cause.type == "ManagedCustomToolError"
                            and cause.details
                            and isinstance(cause.details[0], dict)
                        ):
                            details = cause.details[0]
                            completed = PiCompletedToolCall(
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
                                        "details": {
                                            "error": "Managed custom tool failed."
                                        },
                                    },
                                ),
                                is_error=True,
                            )
                        elif workflow.patched(
                            TOOL_ACTIVITY_FAILURE_AS_RESULT_PATCH_ID
                        ) and _is_temporal_timeout_failure(exc):
                            error = _extract_failure_error(exc)
                            error_message = _tool_activity_failure_message(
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
                            await workflow.execute_activity(
                                PERSIST_PI_EVENTS_ACTIVITY_NAME,
                                args=[session_id, message_id, (failure_event,)],
                                start_to_close_timeout=PERSIST_ACTIVITY_TIMEOUT,
                                schedule_to_close_timeout=PERSIST_SCHEDULE_TIMEOUT,
                                retry_policy=DB_ACTIVITY_RETRY_POLICY,
                            )
                            completed = PiCompletedToolCall(
                                tool_call_id=tool_call_id,
                                result=_build_tool_error_result(error_message),
                                is_error=True,
                            )
                        else:
                            raise
                    next_input = {
                        "type": "tool_result",
                        "callId": tool_call_id_for_result,
                        "result": completed.result,
                        "isError": completed.is_error,
                    }
                    continue

                if action_type == "wait_for_user":
                    return _completed_turn_result(all_events)

                if action_type == "error":
                    return SessionTurnResult(
                        status="failed",
                        output={
                            "error": action.get("error") or {"message": "PI failed."}
                        },
                    )

                raise RuntimeError(f"Unsupported PI steppable action {action_type!r}.")

            raise CancelledError("PI steppable loop cancelled after shutdown")
        except (
            ActivityError,
            ApplicationError,
            CancelledError,
            ChildWorkflowError,
            TimeoutError,
            RuntimeError,
        ) as exc:
            error_payload = _extract_failure_error(exc)
            workflow.logger.exception(
                "session_workflow_turn_failed",
                extra={
                    "session_id": session_id,
                    "message_id": message_id,
                    "error_type": error_payload.get("type"),
                    "error_activity": error_payload.get("activity"),
                },
            )
            await self._suspend_session_sandbox_if_present()
            return SessionTurnResult(
                status="failed",
                output={"error": error_payload},
            )

    async def _advance_pi_steppable(
        self,
        state: PiSteppableState,
        next_input: dict[str, object],
    ) -> PiSteppableAdvanceResult:
        return await workflow.execute_activity(
            PI_STEPPABLE_ADVANCE_ACTIVITY_NAME,
            PiSteppableAdvanceRequest(state=state, input_json=next_input),
            result_type=PiSteppableAdvanceResult,
            start_to_close_timeout=PI_ACTIVITY_TIMEOUT,
            schedule_to_close_timeout=PI_SCHEDULE_TIMEOUT,
            retry_policy=SINGLE_ATTEMPT_ACTIVITY_RETRY_POLICY,
        )

    async def _run_provider_call(
        self,
        *,
        session_id: str,
        message_id: str,
        action: dict[str, object],
        retry_policy: RetryPolicy,
        schedule_to_close_timeout: timedelta,
    ) -> PiProviderCallResult:
        request = action.get("request")
        if not isinstance(request, dict):
            raise RuntimeError("PI call_llm action is missing request.")
        return await workflow.execute_activity(
            RUN_PROVIDER_CALL_ACTIVITY_NAME,
            args=[
                session_id,
                message_id,
                PiProviderCallRequest(
                    kind="provider",
                    model_json=require_dict(request, "model"),
                    context_json=require_dict(request, "context"),
                    options_json=require_dict(request, "options"),
                ),
            ],
            result_type=PiProviderCallResult,
            start_to_close_timeout=PROVIDER_ACTIVITY_TIMEOUT,
            schedule_to_close_timeout=schedule_to_close_timeout,
            retry_policy=retry_policy,
        )

    async def _suspend_session_sandbox_if_present(self) -> None:
        if self._session_id is None:
            return
        try:
            await workflow.execute_activity(
                SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME,
                self._session_id,
                start_to_close_timeout=PERSIST_ACTIVITY_TIMEOUT,
                schedule_to_close_timeout=PERSIST_SCHEDULE_TIMEOUT,
                retry_policy=SANDBOX_LIFECYCLE_ACTIVITY_RETRY_POLICY,
            )
        except Exception:
            # Cleanup path - don't mask the original failure that triggered
            # suspension, but surface the sandbox leak in logs + metrics.
            workflow.logger.exception(
                "session_sandbox_suspend_failed",
                extra={"session_id": self._session_id},
            )
            return
