from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from temporalio.exceptions import (
    ActivityError,
    ApplicationError,
    RetryState,
    TimeoutError as TemporalTimeoutError,
    TimeoutType,
)

from app.workflow import session_workflow as workflow_module
from app.workflow.activities.timeouts import (
    PROVIDER_ACTIVITY_TIMEOUT,
    TOOL_ACTIVITY_TIMEOUT,
    TOOL_SCHEDULE_TIMEOUT,
)
from agent_host.contracts import (
    ClaimedQueuedMessage,
    ExternalToolResultSignal,
    PiCompletedToolCall,
    PiExternalCustomTool,
    PiManagedCustomTool,
    PiProviderCallResult,
    PiSteppableAdvanceResult,
    PiSteppableState,
    PiWorkflowSnapshotRef,
    PreparedSessionExecution,
    SessionTurnEvent,
    SessionTurnResult,
    SessionWorkflowInput,
    SessionWorkflowWakeSignal,
)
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
    RUN_PROVIDER_CALL_ACTIVITY_NAME,
    RUN_TOOL_CALL_ACTIVITY_NAME,
    SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME,
)


class _ContinueAsNewSentinel(Exception):
    pass


def _activity_timeout_error(activity_type: str) -> ActivityError:
    timeout = TemporalTimeoutError(
        "activity StartToClose timeout",
        type=TimeoutType.START_TO_CLOSE,
        last_heartbeat_details=[],
    )
    error = ActivityError(
        "Activity task failed",
        scheduled_event_id=1,
        started_event_id=2,
        identity="test-worker",
        activity_type=activity_type,
        activity_id="activity-id",
        retry_state=RetryState.TIMEOUT,
    )
    error.__cause__ = timeout
    return error


def _build_message(message_id: str = "msg_1") -> ClaimedQueuedMessage:
    return ClaimedQueuedMessage(session_id="sess_123", message_id=message_id)


def _build_prepared(
    message_id: str = "msg_1",
    *,
    llm_config_json: dict | None = None,
) -> PreparedSessionExecution:
    return PreparedSessionExecution(
        session_id="sess_123",
        message_id=message_id,
        attempt=2,
        version_id="ver_123",
        message_parts=[{"type": "text", "text": "Hello"}],
        version_runtime_metadata_json={"agent_host": {"execution_backend": "worker"}},
        llm_config_json=llm_config_json,
    )


def _steppable_completed() -> PiSteppableAdvanceResult:
    return PiSteppableAdvanceResult(
        state=PiSteppableState(
            session_id="sess_123",
            message_id="msg_1",
            attempt=2,
            snapshot_ref=PiWorkflowSnapshotRef(object_key="snap.json"),
        ),
        events=(),
        next_action_json={"type": "wait_for_user"},
    )


def _build_prepared_with_external_tool(
    message_id: str = "msg_1",
) -> PreparedSessionExecution:
    return PreparedSessionExecution(
        session_id="sess_123",
        message_id=message_id,
        attempt=2,
        version_id="ver_123",
        message_parts=[{"type": "text", "text": "Search docs"}],
        version_runtime_metadata_json={"agent_host": {"execution_backend": "worker"}},
        external_custom_tools=(
            PiExternalCustomTool(
                name="repo_search",
                description="Search docs",
                input_schema_json={
                    "type": "object",
                    "properties": {"query": {"type": "string"}},
                    "required": ["query"],
                },
                output_schema_json={
                    "type": "object",
                    "properties": {"matches": {"type": "array"}},
                    "required": ["matches"],
                },
                timeout_seconds=30,
            ),
        ),
    )


def _steppable_call_external_tool() -> PiSteppableAdvanceResult:
    return PiSteppableAdvanceResult(
        state=PiSteppableState(
            session_id="sess_123",
            message_id="msg_1",
            attempt=2,
            snapshot_ref=PiWorkflowSnapshotRef(object_key="snap-tool.json"),
        ),
        events=(),
        next_action_json={
            "type": "call_tool",
            "callId": "call_ext_1",
            "toolCallId": "call_ext_1",
            "tool": "repo_search",
            "input": {"query": "external tools"},
        },
    )


def _build_prepared_with_managed_custom_tool(
    message_id: str = "msg_1",
) -> PreparedSessionExecution:
    return PreparedSessionExecution(
        session_id="sess_123",
        message_id=message_id,
        attempt=2,
        version_id="ver_123",
        message_parts=[{"type": "text", "text": "Run tool"}],
        version_runtime_metadata_json={"agent_host": {"execution_backend": "worker"}},
        managed_custom_tools=(
            PiManagedCustomTool(
                name="flaky_tool",
                description="Flaky managed tool",
                input_schema_json={"type": "object"},
                runtime="typescript",
                handler="tools/flaky.ts:run",
                retry_policy_json={
                    "maximum_attempts": 4,
                    "initial_interval_seconds": 2,
                    "backoff_coefficient": 3.0,
                    "maximum_interval_seconds": 10,
                },
                timeout_seconds=20,
            ),
        ),
    )


def _steppable_call_builtin_tool() -> PiSteppableAdvanceResult:
    return PiSteppableAdvanceResult(
        state=PiSteppableState(
            session_id="sess_123",
            message_id="msg_1",
            attempt=2,
            snapshot_ref=PiWorkflowSnapshotRef(object_key="snap-tool.json"),
        ),
        events=(),
        next_action_json={
            "type": "call_tool",
            "callId": "call_read_1",
            "toolCallId": "tool_read_1",
            "tool": "read",
            "input": {"path": "README.md"},
        },
    )


def _steppable_call_managed_custom_tool() -> PiSteppableAdvanceResult:
    return PiSteppableAdvanceResult(
        state=PiSteppableState(
            session_id="sess_123",
            message_id="msg_1",
            attempt=2,
            snapshot_ref=PiWorkflowSnapshotRef(object_key="snap-tool.json"),
        ),
        events=(),
        next_action_json={
            "type": "call_tool",
            "callId": "call_managed_1",
            "toolCallId": "tool_managed_1",
            "tool": "flaky_tool",
            "input": {"value": 1},
        },
    )


def _steppable_call_llm() -> PiSteppableAdvanceResult:
    return PiSteppableAdvanceResult(
        state=PiSteppableState(
            session_id="sess_123",
            message_id="msg_1",
            attempt=2,
            snapshot_ref=PiWorkflowSnapshotRef(object_key="snap.json"),
        ),
        events=(),
        next_action_json={
            "type": "call_llm",
            "callId": "call_123",
            "request": {
                "model": {"id": "openai/gpt-5.5"},
                "context": {"messages": []},
                "options": {},
            },
        },
    )


@pytest.mark.asyncio
async def test_session_workflow_advances_steppable_pi_and_completes_message() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message()
    claim_results: list[ClaimedQueuedMessage | None] = [message, None]
    completed_results: list[SessionTurnResult] = []
    advance_calls: list[object] = []
    activity_names: list[str] = []

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        activity_names.append(name)
        if name == CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME:
            return claim_results.pop(0)
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            return _build_prepared().as_pi_turn_prepared()
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            assert kwargs["args"] == ["sess_123", "msg_1"]
            return None
        if name == PI_STEPPABLE_ADVANCE_ACTIVITY_NAME:
            assert kwargs["retry_policy"].maximum_attempts == 1
            advance_calls.append(args[0])
            return _steppable_completed()
        if name == PERSIST_PI_PROGRESS_ACTIVITY_NAME:
            return None
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            completed_results.append(kwargs["args"][2])
            return message
        if name == SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME:
            return None
        raise AssertionError(f"Unexpected activity {name!r}")

    wait_calls = 0

    async def wait_condition_side_effect(*args, **kwargs):  # noqa: ANN002, ANN003
        nonlocal wait_calls
        wait_calls += 1
        if wait_calls == 1:
            workflow_instance.wake(SessionWorkflowWakeSignal(trigger="manual"))
            return None
        raise TimeoutError

    with (
        patch.object(
            workflow_module.workflow,
            "wait_condition",
            AsyncMock(side_effect=wait_condition_side_effect),
        ),
        patch.object(
            workflow_module.workflow,
            "execute_activity",
            AsyncMock(side_effect=execute_activity),
        ),
    ):
        run_result = await workflow_instance.run(
            SessionWorkflowInput(
                session_id="sess_123",
                idle_timeout_seconds=1,
                activity_task_queue="dari-sessions-test",
            )
        )

    assert run_result == "idle_timeout"
    assert len(advance_calls) == 1
    assert completed_results == [
        SessionTurnResult(status="completed", output={"parts": []})
    ]
    complete_index = activity_names.index(COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME)
    next_claim_index = activity_names.index(
        CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
        complete_index + 1,
    )
    queue_drained_suspend_index = activity_names.index(
        SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME
    )
    assert complete_index < next_claim_index < queue_drained_suspend_index


@pytest.mark.asyncio
async def test_session_workflow_waits_for_external_tool_result_and_resumes() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message()
    claim_results: list[ClaimedQueuedMessage | None] = [message, None]
    advance_results = [_steppable_call_external_tool(), _steppable_completed()]
    requested_events: list[SessionTurnEvent] = []
    completed_results: list[SessionTurnResult] = []
    advance_inputs: list[dict[str, object]] = []

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        if name == CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME:
            return claim_results.pop(0)
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            return _build_prepared_with_external_tool().as_pi_turn_prepared()
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            return None
        if name == PI_STEPPABLE_ADVANCE_ACTIVITY_NAME:
            advance_inputs.append(args[0].input_json)
            return advance_results.pop(0)
        if name == PERSIST_PI_PROGRESS_ACTIVITY_NAME:
            return None
        if name == PERSIST_EXTERNAL_TOOL_REQUEST_ACTIVITY_NAME:
            requested_events.extend(kwargs["args"][2])
            return None
        if name == DELIVER_TOOL_CALL_WEBHOOK_ACTIVITY_NAME:
            return None
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            completed_results.append(kwargs["args"][2])
            return message
        if name == SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME:
            return None
        raise AssertionError(f"Unexpected activity {name!r}")

    wait_calls = 0

    async def wait_condition_side_effect(predicate, *args, **kwargs):  # noqa: ANN002, ANN003
        nonlocal wait_calls
        wait_calls += 1
        if wait_calls == 1:
            workflow_instance.wake(SessionWorkflowWakeSignal(trigger="manual"))
            return None
        if wait_calls == 2:
            assert not predicate()
            workflow_instance.external_tool_result(
                ExternalToolResultSignal(
                    session_id="sess_123",
                    message_id="msg_1",
                    tool_call_id="call_ext_1",
                    result={"matches": ["docs/tools/custom.mdx"]},
                    is_error=False,
                )
            )
            assert predicate()
            return None
        raise TimeoutError

    with (
        patch.object(
            workflow_module.workflow,
            "wait_condition",
            AsyncMock(side_effect=wait_condition_side_effect),
        ),
        patch.object(
            workflow_module.workflow,
            "execute_activity",
            AsyncMock(side_effect=execute_activity),
        ),
        patch.object(
            workflow_module.workflow,
            "now",
            MagicMock(return_value=datetime(2026, 5, 4, tzinfo=UTC)),
        ),
    ):
        run_result = await workflow_instance.run(
            SessionWorkflowInput(session_id="sess_123", idle_timeout_seconds=1)
        )

    assert run_result == "idle_timeout"
    assert [event.event_type for event in requested_events] == ["tool.call_requested"]
    assert requested_events[0].data["tool_name"] == "repo_search"
    assert advance_inputs[1] == {
        "type": "tool_result",
        "callId": "call_ext_1",
        "result": {
            "content": [
                {
                    "type": "text",
                    "text": '{"matches":["docs/tools/custom.mdx"]}',
                }
            ],
            "details": {"matches": ["docs/tools/custom.mdx"]},
        },
        "isError": False,
    }
    assert completed_results == [
        SessionTurnResult(status="completed", output={"parts": []})
    ]


@pytest.mark.asyncio
async def test_session_workflow_preserves_schedule_timeout_for_builtin_tools() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message()
    claim_results: list[ClaimedQueuedMessage | None] = [message, None]
    advance_results = [_steppable_call_builtin_tool(), _steppable_completed()]
    tool_timeouts = []
    tool_request_events: list[SessionTurnEvent] = []

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        if name == CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME:
            return claim_results.pop(0)
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            return _build_prepared().as_pi_turn_prepared()
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            return None
        if name == PI_STEPPABLE_ADVANCE_ACTIVITY_NAME:
            return advance_results.pop(0)
        if name == PERSIST_PI_PROGRESS_ACTIVITY_NAME:
            return None
        if name == PERSIST_PI_EVENTS_ACTIVITY_NAME:
            tool_request_events.extend(kwargs["args"][2])
            return None
        if name == RUN_TOOL_CALL_ACTIVITY_NAME:
            tool_timeouts.append(
                (
                    kwargs["retry_policy"].maximum_attempts,
                    kwargs["start_to_close_timeout"],
                    kwargs["schedule_to_close_timeout"],
                )
            )
            return PiCompletedToolCall(
                tool_call_id="tool_read_1",
                result={"content": [{"type": "text", "text": "ok"}]},
                is_error=False,
            )
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            return message
        if name == SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME:
            return None
        raise AssertionError(f"Unexpected activity {name!r}")

    wait_calls = 0

    async def wait_condition_side_effect(*args, **kwargs):  # noqa: ANN002, ANN003
        nonlocal wait_calls
        wait_calls += 1
        if wait_calls == 1:
            workflow_instance.wake(SessionWorkflowWakeSignal(trigger="manual"))
            return None
        raise TimeoutError

    with (
        patch.object(
            workflow_module.workflow,
            "wait_condition",
            AsyncMock(side_effect=wait_condition_side_effect),
        ),
        patch.object(
            workflow_module.workflow,
            "execute_activity",
            AsyncMock(side_effect=execute_activity),
        ),
    ):
        await workflow_instance.run(
            SessionWorkflowInput(session_id="sess_123", idle_timeout_seconds=1)
        )

    assert tool_timeouts == [
        (
            1,
            TOOL_ACTIVITY_TIMEOUT,
            TOOL_SCHEDULE_TIMEOUT,
        )
    ]
    assert [event.event_type for event in tool_request_events] == [
        "tool.call_requested"
    ]
    assert tool_request_events[0].data == {
        "tool_call_id": "tool_read_1",
        "tool_name": "read",
        "arguments": {"path": "README.md"},
        "attempt": 2,
    }


@pytest.mark.asyncio
async def test_session_workflow_returns_tool_error_when_builtin_tool_times_out() -> (
    None
):
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message()
    claim_results: list[ClaimedQueuedMessage | None] = [message, None]
    advance_results = [_steppable_call_builtin_tool(), _steppable_completed()]
    advance_inputs: list[dict[str, object]] = []
    persisted_events: list[SessionTurnEvent] = []
    completed_results: list[SessionTurnResult] = []

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        if name == CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME:
            return claim_results.pop(0)
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            return _build_prepared().as_pi_turn_prepared()
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            return None
        if name == PI_STEPPABLE_ADVANCE_ACTIVITY_NAME:
            advance_inputs.append(args[0].input_json)
            return advance_results.pop(0)
        if name == PERSIST_PI_PROGRESS_ACTIVITY_NAME:
            return None
        if name == PERSIST_PI_EVENTS_ACTIVITY_NAME:
            persisted_events.extend(kwargs["args"][2])
            return None
        if name == RUN_TOOL_CALL_ACTIVITY_NAME:
            raise _activity_timeout_error(RUN_TOOL_CALL_ACTIVITY_NAME)
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            completed_results.append(kwargs["args"][2])
            return message
        if name == SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME:
            return None
        raise AssertionError(f"Unexpected activity {name!r}")

    wait_calls = 0

    async def wait_condition_side_effect(*args, **kwargs):  # noqa: ANN002, ANN003
        nonlocal wait_calls
        wait_calls += 1
        if wait_calls == 1:
            workflow_instance.wake(SessionWorkflowWakeSignal(trigger="manual"))
            return None
        raise TimeoutError

    with (
        patch.object(
            workflow_module.workflow,
            "wait_condition",
            AsyncMock(side_effect=wait_condition_side_effect),
        ),
        patch.object(
            workflow_module.workflow,
            "execute_activity",
            AsyncMock(side_effect=execute_activity),
        ),
    ):
        run_result = await workflow_instance.run(
            SessionWorkflowInput(session_id="sess_123", idle_timeout_seconds=1)
        )

    assert run_result == "idle_timeout"
    assert advance_inputs[1] == {
        "type": "tool_result",
        "callId": "call_read_1",
        "result": {
            "content": [
                {
                    "type": "text",
                    "text": "Tool read failed: activity StartToClose timeout",
                }
            ],
            "details": {"error": "Tool read failed: activity StartToClose timeout"},
        },
        "isError": True,
    }
    assert [event.event_type for event in persisted_events] == [
        "tool.call_requested",
        "tool.call_failed",
    ]
    assert persisted_events[1].data == {
        "tool_call_id": "tool_read_1",
        "tool_name": "read",
        "error": "Tool read failed: activity StartToClose timeout",
        "is_error": True,
        "reason": "activity_timeout",
        "activity": RUN_TOOL_CALL_ACTIVITY_NAME,
    }
    assert completed_results == [
        SessionTurnResult(status="completed", output={"parts": []})
    ]


@pytest.mark.asyncio
async def test_session_workflow_uses_manifest_retry_policy_for_managed_custom_tools() -> (
    None
):
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message()
    claim_results: list[ClaimedQueuedMessage | None] = [message, None]
    advance_results = [_steppable_call_managed_custom_tool(), _steppable_completed()]
    tool_retry_attempts: list[int] = []
    tool_timeouts = []
    advance_inputs: list[dict[str, object]] = []

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        if name == CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME:
            return claim_results.pop(0)
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            return _build_prepared_with_managed_custom_tool().as_pi_turn_prepared()
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            return None
        if name == PI_STEPPABLE_ADVANCE_ACTIVITY_NAME:
            advance_inputs.append(args[0].input_json)
            return advance_results.pop(0)
        if name == PERSIST_PI_PROGRESS_ACTIVITY_NAME:
            return None
        if name == PERSIST_PI_EVENTS_ACTIVITY_NAME:
            return None
        if name == RUN_TOOL_CALL_ACTIVITY_NAME:
            tool_retry_attempts.append(kwargs["retry_policy"].maximum_attempts)
            tool_timeouts.append(
                (
                    kwargs["start_to_close_timeout"],
                    kwargs["schedule_to_close_timeout"],
                )
            )
            return PiCompletedToolCall(
                tool_call_id="tool_managed_1",
                result={"content": [{"type": "text", "text": "ok"}]},
                is_error=False,
            )
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            return message
        if name == SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME:
            return None
        raise AssertionError(f"Unexpected activity {name!r}")

    wait_calls = 0

    async def wait_condition_side_effect(*args, **kwargs):  # noqa: ANN002, ANN003
        nonlocal wait_calls
        wait_calls += 1
        if wait_calls == 1:
            workflow_instance.wake(SessionWorkflowWakeSignal(trigger="manual"))
            return None
        raise TimeoutError

    with (
        patch.object(
            workflow_module.workflow,
            "wait_condition",
            AsyncMock(side_effect=wait_condition_side_effect),
        ),
        patch.object(
            workflow_module.workflow,
            "execute_activity",
            AsyncMock(side_effect=execute_activity),
        ),
    ):
        await workflow_instance.run(
            SessionWorkflowInput(session_id="sess_123", idle_timeout_seconds=1)
        )

    assert tool_retry_attempts == [4]
    assert tool_timeouts == [
        (
            timedelta(seconds=22),
            timedelta(seconds=116),
        )
    ]
    assert advance_inputs[1] == {
        "type": "tool_result",
        "callId": "call_managed_1",
        "result": {"content": [{"type": "text", "text": "ok"}]},
        "isError": False,
    }


@pytest.mark.asyncio
async def test_session_workflow_uses_manifest_retry_policy_for_provider_calls() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message()
    claim_results: list[ClaimedQueuedMessage | None] = [message, None]
    advance_results = [_steppable_call_llm(), _steppable_completed()]
    provider_retry_attempts: list[int] = []
    provider_timeouts = []

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        if name == CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME:
            return claim_results.pop(0)
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            return _build_prepared(
                llm_config_json={
                    "retry_policy": {
                        "maximum_attempts": 5,
                        "initial_interval_seconds": 2,
                        "backoff_coefficient": 2.0,
                        "maximum_interval_seconds": 10,
                    }
                }
            ).as_pi_turn_prepared()
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            return None
        if name == PI_STEPPABLE_ADVANCE_ACTIVITY_NAME:
            return advance_results.pop(0)
        if name == PERSIST_PI_PROGRESS_ACTIVITY_NAME:
            return None
        if name == RUN_PROVIDER_CALL_ACTIVITY_NAME:
            provider_retry_attempts.append(kwargs["retry_policy"].maximum_attempts)
            provider_timeouts.append(
                (
                    kwargs["start_to_close_timeout"],
                    kwargs["schedule_to_close_timeout"],
                )
            )
            return PiProviderCallResult(
                kind="assistant_message",
                message_json={"role": "assistant", "content": []},
            )
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            return message
        if name == SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME:
            return None
        raise AssertionError(f"Unexpected activity {name!r}")

    wait_calls = 0

    async def wait_condition_side_effect(*args, **kwargs):  # noqa: ANN002, ANN003
        nonlocal wait_calls
        wait_calls += 1
        if wait_calls == 1:
            workflow_instance.wake(SessionWorkflowWakeSignal(trigger="manual"))
            return None
        raise TimeoutError

    with (
        patch.object(
            workflow_module.workflow,
            "wait_condition",
            AsyncMock(side_effect=wait_condition_side_effect),
        ),
        patch.object(
            workflow_module.workflow,
            "execute_activity",
            AsyncMock(side_effect=execute_activity),
        ),
    ):
        await workflow_instance.run(
            SessionWorkflowInput(session_id="sess_123", idle_timeout_seconds=1)
        )

    assert provider_retry_attempts == [5]
    assert provider_timeouts == [
        (
            PROVIDER_ACTIVITY_TIMEOUT,
            timedelta(seconds=184),
        )
    ]


@pytest.mark.asyncio
async def test_session_workflow_does_not_duplicate_persisted_progress_events_on_completion() -> (
    None
):
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message()
    claim_results: list[ClaimedQueuedMessage | None] = [message, None]
    completed_results: list[SessionTurnResult] = []
    persisted_events: list[SessionTurnEvent] = []
    turn_event = SessionTurnEvent(
        event_type="pi.agent_end",
        data={
            "messages": [
                {
                    "role": "assistant",
                    "content": [{"type": "text", "text": "done"}],
                }
            ]
        },
    )

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        if name == CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME:
            return claim_results.pop(0)
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            return _build_prepared().as_pi_turn_prepared()
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            return None
        if name == PI_STEPPABLE_ADVANCE_ACTIVITY_NAME:
            return PiSteppableAdvanceResult(
                state=PiSteppableState(
                    session_id="sess_123",
                    message_id="msg_1",
                    attempt=2,
                    snapshot_ref=PiWorkflowSnapshotRef(object_key="snap.json"),
                ),
                events=(turn_event,),
                next_action_json={"type": "wait_for_user"},
            )
        if name == PERSIST_PI_PROGRESS_ACTIVITY_NAME:
            persisted_events.extend(kwargs["args"][3])
            return None
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            completed_results.append(kwargs["args"][2])
            return message
        if name == SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME:
            return None
        raise AssertionError(f"Unexpected activity {name!r}")

    async def wait_condition_side_effect(*args, **kwargs):  # noqa: ANN002, ANN003
        workflow_instance.wake(SessionWorkflowWakeSignal(trigger="manual"))
        if completed_results:
            raise TimeoutError
        return None

    with (
        patch.object(
            workflow_module.workflow,
            "wait_condition",
            AsyncMock(side_effect=wait_condition_side_effect),
        ),
        patch.object(
            workflow_module.workflow,
            "execute_activity",
            AsyncMock(side_effect=execute_activity),
        ),
    ):
        run_result = await workflow_instance.run(
            SessionWorkflowInput(session_id="sess_123", idle_timeout_seconds=1)
        )

    assert run_result == "idle_timeout"
    assert persisted_events == [turn_event]
    assert completed_results == [
        SessionTurnResult(
            status="completed",
            output={"parts": [{"type": "text", "text": "done"}]},
        )
    ]


@pytest.mark.asyncio
async def test_session_workflow_records_failed_message_when_steppable_pi_fails() -> (
    None
):
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message()
    claim_results: list[ClaimedQueuedMessage | None] = [message, None]
    completed_results: list[SessionTurnResult] = []
    activity_names: list[str] = []

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        activity_names.append(name)
        if name == CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME:
            return claim_results.pop(0)
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            return _build_prepared().as_pi_turn_prepared()
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            return None
        if name == PI_STEPPABLE_ADVANCE_ACTIVITY_NAME:
            raise RuntimeError("steppable failed")
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            completed_results.append(kwargs["args"][2])
            return message
        if name == SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME:
            return None
        raise AssertionError(f"Unexpected activity {name!r}")

    wait_condition_calls = 0

    async def wait_condition_side_effect(*args, **kwargs):  # noqa: ANN002, ANN003
        nonlocal wait_condition_calls
        wait_condition_calls += 1
        if wait_condition_calls == 1:
            workflow_instance.wake(SessionWorkflowWakeSignal(trigger="manual"))
            return None
        raise TimeoutError

    with (
        patch.object(
            workflow_module.workflow,
            "wait_condition",
            AsyncMock(side_effect=wait_condition_side_effect),
        ),
        patch.object(
            workflow_module.workflow,
            "execute_activity",
            AsyncMock(side_effect=execute_activity),
        ),
        patch.object(workflow_module.workflow, "logger", MagicMock()),
    ):
        run_result = await workflow_instance.run(
            SessionWorkflowInput(session_id="sess_123", idle_timeout_seconds=1)
        )

    assert run_result == "idle_timeout"
    assert completed_results[0].status == "failed"
    assert completed_results[0].output is not None
    assert completed_results[0].output["error"]["message"] == "steppable failed"
    assert SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME in activity_names


@pytest.mark.asyncio
async def test_session_workflow_returns_idle_timeout_when_no_signal_arrives() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    activity_names: list[str] = []

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        activity_names.append(name)
        return None

    with (
        patch.object(
            workflow_module.workflow,
            "wait_condition",
            AsyncMock(side_effect=TimeoutError),
        ),
        patch.object(
            workflow_module.workflow,
            "execute_activity",
            AsyncMock(side_effect=execute_activity),
        ),
    ):
        result = await workflow_instance.run(
            SessionWorkflowInput(session_id="sess_123", idle_timeout_seconds=1)
        )

    assert result == "idle_timeout"
    assert activity_names == [SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME]


@pytest.mark.asyncio
async def test_session_workflow_continues_as_new_preserves_task_queues() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message()
    claim_results: list[ClaimedQueuedMessage | None] = [message, None]

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        if name == CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME:
            return claim_results.pop(0)
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            return _build_prepared().as_pi_turn_prepared()
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            return None
        if name == PI_STEPPABLE_ADVANCE_ACTIVITY_NAME:
            return _steppable_completed()
        if name == PERSIST_PI_PROGRESS_ACTIVITY_NAME:
            return None
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            return message
        return None

    async def wait_condition_side_effect(*args, **kwargs):  # noqa: ANN002, ANN003
        workflow_instance.wake(SessionWorkflowWakeSignal(trigger="manual"))
        return None

    continue_calls: list[SessionWorkflowInput] = []

    def record_continue_as_new(new_input: SessionWorkflowInput) -> None:
        continue_calls.append(new_input)
        raise _ContinueAsNewSentinel

    with (
        patch.object(
            workflow_module.workflow,
            "wait_condition",
            AsyncMock(side_effect=wait_condition_side_effect),
        ),
        patch.object(
            workflow_module.workflow,
            "execute_activity",
            AsyncMock(side_effect=execute_activity),
        ),
        patch.object(
            workflow_module.workflow,
            "continue_as_new",
            MagicMock(side_effect=record_continue_as_new),
        ),
        pytest.raises(_ContinueAsNewSentinel),
    ):
        await workflow_instance.run(
            SessionWorkflowInput(
                session_id="sess_123",
                idle_timeout_seconds=7,
                activity_task_queue="dari-sessions-test",
                continue_as_new_after_messages=1,
            )
        )

    assert continue_calls == [
        SessionWorkflowInput(
            session_id="sess_123",
            idle_timeout_seconds=7,
            continue_as_new_after_messages=1,
            activity_task_queue="dari-sessions-test",
        )
    ]


@pytest.mark.asyncio
async def test_complete_processed_message_retryable_failure_propagates() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message()
    claim_results: list[ClaimedQueuedMessage | None] = [message, None]

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        if name == CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME:
            return claim_results.pop(0)
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            return _build_prepared().as_pi_turn_prepared()
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            return None
        if name == PI_STEPPABLE_ADVANCE_ACTIVITY_NAME:
            return _steppable_completed()
        if name == PERSIST_PI_PROGRESS_ACTIVITY_NAME:
            return None
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            raise ApplicationError("db unreachable", non_retryable=False)
        return None

    async def wait_condition_side_effect(*args, **kwargs):  # noqa: ANN002, ANN003
        workflow_instance.wake(SessionWorkflowWakeSignal(trigger="manual"))
        return None

    with (
        patch.object(
            workflow_module.workflow,
            "wait_condition",
            AsyncMock(side_effect=wait_condition_side_effect),
        ),
        patch.object(
            workflow_module.workflow,
            "execute_activity",
            AsyncMock(side_effect=execute_activity),
        ),
        pytest.raises(ApplicationError, match="db unreachable"),
    ):
        await workflow_instance.run(
            SessionWorkflowInput(session_id="sess_123", idle_timeout_seconds=1)
        )


@pytest.mark.asyncio
async def test_session_workflow_returns_external_tool_validation_error_to_pi() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message()
    claim_results: list[ClaimedQueuedMessage | None] = [message, None]
    invalid_tool_call = _steppable_call_external_tool()
    invalid_tool_call.next_action_json["input"] = {"query": 123}
    advance_results = [invalid_tool_call, _steppable_completed()]
    advance_inputs: list[dict[str, object]] = []
    failed_events: list[SessionTurnEvent] = []

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        if name == CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME:
            return claim_results.pop(0)
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            return _build_prepared_with_external_tool().as_pi_turn_prepared()
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            return None
        if name == PI_STEPPABLE_ADVANCE_ACTIVITY_NAME:
            advance_inputs.append(args[0].input_json)
            return advance_results.pop(0)
        if name == PERSIST_PI_PROGRESS_ACTIVITY_NAME:
            return None
        if name == PERSIST_PI_EVENTS_ACTIVITY_NAME:
            failed_events.extend(kwargs["args"][2])
            return None
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            return message
        if name == SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME:
            return None
        raise AssertionError(f"Unexpected activity {name!r}")

    wait_calls = 0

    async def wait_condition_side_effect(*args, **kwargs):  # noqa: ANN002, ANN003
        nonlocal wait_calls
        wait_calls += 1
        if wait_calls == 1:
            workflow_instance.wake(SessionWorkflowWakeSignal(trigger="manual"))
            return None
        raise TimeoutError

    with (
        patch.object(
            workflow_module.workflow,
            "wait_condition",
            AsyncMock(side_effect=wait_condition_side_effect),
        ),
        patch.object(
            workflow_module.workflow,
            "execute_activity",
            AsyncMock(side_effect=execute_activity),
        ),
    ):
        run_result = await workflow_instance.run(
            SessionWorkflowInput(session_id="sess_123", idle_timeout_seconds=1)
        )

    assert run_result == "idle_timeout"
    assert [event.event_type for event in failed_events] == ["tool.call_failed"]
    assert failed_events[0].data["reason"] == "input_schema_validation_failed"
    assert advance_inputs[1]["type"] == "tool_result"
    assert advance_inputs[1]["callId"] == "call_ext_1"
    assert advance_inputs[1]["isError"] is True


@pytest.mark.asyncio
async def test_session_workflow_returns_external_tool_timeout_to_pi() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message()
    claim_results: list[ClaimedQueuedMessage | None] = [message, None]
    advance_results = [_steppable_call_external_tool(), _steppable_completed()]
    advance_inputs: list[dict[str, object]] = []
    timeout_events: list[SessionTurnEvent] = []

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        if name == CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME:
            return claim_results.pop(0)
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            return _build_prepared_with_external_tool().as_pi_turn_prepared()
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            return None
        if name == PI_STEPPABLE_ADVANCE_ACTIVITY_NAME:
            advance_inputs.append(args[0].input_json)
            return advance_results.pop(0)
        if name == PERSIST_PI_PROGRESS_ACTIVITY_NAME:
            return None
        if name == PERSIST_EXTERNAL_TOOL_REQUEST_ACTIVITY_NAME:
            return None
        if name == DELIVER_TOOL_CALL_WEBHOOK_ACTIVITY_NAME:
            return None
        if name == PERSIST_PI_EVENTS_ACTIVITY_NAME:
            timeout_events.extend(kwargs["args"][2])
            return None
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            return message
        if name == SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME:
            return None
        raise AssertionError(f"Unexpected activity {name!r}")

    wait_calls = 0

    async def wait_condition_side_effect(*args, **kwargs):  # noqa: ANN002, ANN003
        nonlocal wait_calls
        wait_calls += 1
        if wait_calls == 1:
            workflow_instance.wake(SessionWorkflowWakeSignal(trigger="manual"))
            return None
        raise TimeoutError

    with (
        patch.object(
            workflow_module.workflow,
            "wait_condition",
            AsyncMock(side_effect=wait_condition_side_effect),
        ),
        patch.object(
            workflow_module.workflow,
            "execute_activity",
            AsyncMock(side_effect=execute_activity),
        ),
        patch.object(
            workflow_module.workflow,
            "now",
            MagicMock(return_value=datetime(2026, 5, 4, tzinfo=UTC)),
        ),
    ):
        run_result = await workflow_instance.run(
            SessionWorkflowInput(session_id="sess_123", idle_timeout_seconds=1)
        )

    assert run_result == "idle_timeout"
    assert [event.event_type for event in timeout_events] == ["tool.call_failed"]
    assert timeout_events[0].data["reason"] == "timeout"
    assert advance_inputs[1]["type"] == "tool_result"
    assert advance_inputs[1]["callId"] == "call_ext_1"
    assert advance_inputs[1]["isError"] is True


@pytest.mark.asyncio
async def test_session_workflow_converts_managed_custom_tool_error_to_tool_result() -> (
    None
):
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message()
    claim_results: list[ClaimedQueuedMessage | None] = [message, None]
    advance_results = [_steppable_call_managed_custom_tool(), _steppable_completed()]
    advance_inputs: list[dict[str, object]] = []

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        if name == CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME:
            return claim_results.pop(0)
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            return _build_prepared_with_managed_custom_tool().as_pi_turn_prepared()
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            return None
        if name == PI_STEPPABLE_ADVANCE_ACTIVITY_NAME:
            advance_inputs.append(args[0].input_json)
            return advance_results.pop(0)
        if name == PERSIST_PI_PROGRESS_ACTIVITY_NAME:
            return None
        if name == PERSIST_PI_EVENTS_ACTIVITY_NAME:
            return None
        if name == RUN_TOOL_CALL_ACTIVITY_NAME:
            cause = ApplicationError(
                "managed failed",
                {
                    "tool_call_id": "tool_managed_1",
                    "result": {"content": [{"type": "text", "text": "failed"}]},
                    "retryable": False,
                },
                type="ManagedCustomToolError",
                non_retryable=True,
            )
            exc = ActivityError(
                "Activity task failed",
                scheduled_event_id=1,
                started_event_id=2,
                identity="test-worker",
                activity_type=RUN_TOOL_CALL_ACTIVITY_NAME,
                activity_id="activity-1",
                retry_state=None,
            )
            exc.__cause__ = cause
            raise exc
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            return message
        if name == SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME:
            return None
        raise AssertionError(f"Unexpected activity {name!r}")

    wait_calls = 0

    async def wait_condition_side_effect(*args, **kwargs):  # noqa: ANN002, ANN003
        nonlocal wait_calls
        wait_calls += 1
        if wait_calls == 1:
            workflow_instance.wake(SessionWorkflowWakeSignal(trigger="manual"))
            return None
        raise TimeoutError

    with (
        patch.object(
            workflow_module.workflow,
            "wait_condition",
            AsyncMock(side_effect=wait_condition_side_effect),
        ),
        patch.object(
            workflow_module.workflow,
            "execute_activity",
            AsyncMock(side_effect=execute_activity),
        ),
    ):
        run_result = await workflow_instance.run(
            SessionWorkflowInput(session_id="sess_123", idle_timeout_seconds=1)
        )

    assert run_result == "idle_timeout"
    assert advance_inputs[1] == {
        "type": "tool_result",
        "callId": "call_managed_1",
        "result": {"content": [{"type": "text", "text": "failed"}]},
        "isError": True,
    }


@pytest.mark.asyncio
async def test_complete_processed_message_non_retryable_failure_is_dropped() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message()
    claim_results: list[ClaimedQueuedMessage | None] = [message, None]

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        if name == CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME:
            return claim_results.pop(0)
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            return _build_prepared().as_pi_turn_prepared()
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            return None
        if name == PI_STEPPABLE_ADVANCE_ACTIVITY_NAME:
            return _steppable_completed()
        if name == PERSIST_PI_PROGRESS_ACTIVITY_NAME:
            return None
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            raise ApplicationError("message deleted", non_retryable=True)
        if name == SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME:
            return None
        raise AssertionError(f"Unexpected activity {name!r}")

    wait_calls = 0

    async def wait_condition_side_effect(*args, **kwargs):  # noqa: ANN002, ANN003
        nonlocal wait_calls
        wait_calls += 1
        if wait_calls == 1:
            workflow_instance.wake(SessionWorkflowWakeSignal(trigger="manual"))
            return None
        raise TimeoutError

    with (
        patch.object(
            workflow_module.workflow,
            "wait_condition",
            AsyncMock(side_effect=wait_condition_side_effect),
        ),
        patch.object(
            workflow_module.workflow,
            "execute_activity",
            AsyncMock(side_effect=execute_activity),
        ),
        patch.object(workflow_module.workflow, "logger", MagicMock()),
    ):
        run_result = await workflow_instance.run(
            SessionWorkflowInput(session_id="sess_123", idle_timeout_seconds=1)
        )

    assert run_result == "idle_timeout"
    assert workflow_instance.get_state().processed_message_count == 1
