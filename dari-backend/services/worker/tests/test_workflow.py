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
from app.workflow import starter_agent_workflow as starter_workflow_module
from app.workflow.activities.timeouts import (
    PROVIDER_ACTIVITY_HEARTBEAT_TIMEOUT,
    PROVIDER_ACTIVITY_TIMEOUT,
    TOOL_ACTIVITY_TIMEOUT,
    TOOL_SCHEDULE_TIMEOUT,
)
from agent_host.contracts import (
    ClaimedQueuedMessage,
    ExternalToolResultSignal,
    RuntimeCompletedToolCall,
    RuntimeExternalCustomTool,
    RuntimeManagedCustomTool,
    RuntimeLlmCallResult,
    RuntimeAdvanceResult,
    RuntimeAdvanceState,
    RuntimeStateRef,
    PreparedSessionExecution,
    SessionTurnEvent,
    SessionTurnResult,
    SessionWorkflowInput,
    SessionWorkflowWakeSignal,
    StarterAgentPublishWorkflowInput,
)
from app.activity_names import (
    CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
    COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME,
    DELIVER_TOOL_CALL_WEBHOOK_ACTIVITY_NAME,
    PERSIST_EXTERNAL_TOOL_REQUEST_ACTIVITY_NAME,
    MARK_STARTER_AGENT_PUBLISH_FAILED_ACTIVITY_NAME,
    PERSIST_RUNTIME_EVENTS_ACTIVITY_NAME,
    PERSIST_RUNTIME_PROGRESS_ACTIVITY_NAME,
    RUNTIME_ADVANCE_ACTIVITY_NAME,
    PREPARE_SESSION_EXECUTION_ACTIVITY_NAME,
    PROVISION_SESSION_SANDBOX_ACTIVITY_NAME,
    PUBLISH_STARTER_AGENT_ACTIVITY_NAME,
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
    state_ref: RuntimeStateRef | None = None,
) -> PreparedSessionExecution:
    return PreparedSessionExecution(
        session_id="sess_123",
        message_id=message_id,
        attempt=2,
        version_id="ver_123",
        harness_kind="pi",
        harness_protocol="dari-runtime-v1",
        message_parts=[{"type": "text", "text": "Hello"}],
        version_runtime_metadata_json={"agent_host": {"execution_backend": "worker"}},
        llm_config_json=llm_config_json,
        state_ref=state_ref,
    )


def _steppable_completed() -> RuntimeAdvanceResult:
    return RuntimeAdvanceResult(
        state=RuntimeAdvanceState(
            session_id="sess_123",
            message_id="msg_1",
            attempt=2,
            state_ref=RuntimeStateRef(object_key="snap.json"),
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
        harness_kind="pi",
        harness_protocol="dari-runtime-v1",
        message_parts=[{"type": "text", "text": "Search docs"}],
        version_runtime_metadata_json={"agent_host": {"execution_backend": "worker"}},
        external_custom_tools=(
            RuntimeExternalCustomTool(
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


def _steppable_call_external_tool() -> RuntimeAdvanceResult:
    return RuntimeAdvanceResult(
        state=RuntimeAdvanceState(
            session_id="sess_123",
            message_id="msg_1",
            attempt=2,
            state_ref=RuntimeStateRef(object_key="snap-tool.json"),
        ),
        events=(),
        next_action_json={
            "type": "call_tool",
            "call_id": "call_ext_1",
            "tool_call_id": "call_ext_1",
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
        harness_kind="pi",
        harness_protocol="dari-runtime-v1",
        message_parts=[{"type": "text", "text": "Run tool"}],
        version_runtime_metadata_json={"agent_host": {"execution_backend": "worker"}},
        managed_custom_tools=(
            RuntimeManagedCustomTool(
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


def _steppable_call_builtin_tool() -> RuntimeAdvanceResult:
    return RuntimeAdvanceResult(
        state=RuntimeAdvanceState(
            session_id="sess_123",
            message_id="msg_1",
            attempt=2,
            state_ref=RuntimeStateRef(object_key="snap-tool.json"),
        ),
        events=(),
        next_action_json={
            "type": "call_tool",
            "call_id": "call_read_1",
            "tool_call_id": "tool_read_1",
            "tool": "read",
            "input": {"path": "README.md"},
        },
    )


def _steppable_call_managed_custom_tool() -> RuntimeAdvanceResult:
    return RuntimeAdvanceResult(
        state=RuntimeAdvanceState(
            session_id="sess_123",
            message_id="msg_1",
            attempt=2,
            state_ref=RuntimeStateRef(object_key="snap-tool.json"),
        ),
        events=(),
        next_action_json={
            "type": "call_tool",
            "call_id": "call_managed_1",
            "tool_call_id": "tool_managed_1",
            "tool": "flaky_tool",
            "input": {"value": 1},
        },
    )


def _steppable_call_llm() -> RuntimeAdvanceResult:
    return RuntimeAdvanceResult(
        state=RuntimeAdvanceState(
            session_id="sess_123",
            message_id="msg_1",
            attempt=2,
            state_ref=RuntimeStateRef(object_key="snap.json"),
        ),
        events=(),
        next_action_json={
            "type": "call_llm",
            "call_id": "call_123",
            "request": {
                "model": {"id": "openai/gpt-5.5"},
                "context": {"messages": []},
                "options": {},
            },
        },
    )


def test_session_workflow_signals_update_queryable_state() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    workflow_instance.wake(SessionWorkflowWakeSignal(trigger="manual"))
    workflow_instance.shutdown()

    state = workflow_instance.get_state()

    assert state.session_id is None
    assert state.wake_count == 1
    assert state.shutdown_requested is True
    assert state.current_message_id is None
    assert state.processed_message_count == 0


@pytest.mark.asyncio
async def test_session_workflow_advances_runtime_and_completes_message() -> None:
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
            return _build_prepared().as_runtime_turn_prepared()
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            assert kwargs["args"] == ["sess_123", "msg_1"]
            return None
        if name == RUNTIME_ADVANCE_ACTIVITY_NAME:
            assert kwargs["retry_policy"].maximum_attempts == 1
            advance_calls.append(args[0])
            return _steppable_completed()
        if name == PERSIST_RUNTIME_PROGRESS_ACTIVITY_NAME:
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
            return _build_prepared_with_external_tool().as_runtime_turn_prepared()
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            return None
        if name == RUNTIME_ADVANCE_ACTIVITY_NAME:
            advance_inputs.append(args[0].input_json)
            return advance_results.pop(0)
        if name == PERSIST_RUNTIME_PROGRESS_ACTIVITY_NAME:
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
        "call_id": "call_ext_1",
        "result": {
            "content": [
                {
                    "type": "text",
                    "text": '{"matches":["docs/tools/custom.mdx"]}',
                }
            ],
            "details": {"matches": ["docs/tools/custom.mdx"]},
        },
        "is_error": False,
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
            return _build_prepared().as_runtime_turn_prepared()
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            return None
        if name == RUNTIME_ADVANCE_ACTIVITY_NAME:
            return advance_results.pop(0)
        if name == PERSIST_RUNTIME_PROGRESS_ACTIVITY_NAME:
            return None
        if name == PERSIST_RUNTIME_EVENTS_ACTIVITY_NAME:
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
            return RuntimeCompletedToolCall(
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
            return _build_prepared().as_runtime_turn_prepared()
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            return None
        if name == RUNTIME_ADVANCE_ACTIVITY_NAME:
            advance_inputs.append(args[0].input_json)
            return advance_results.pop(0)
        if name == PERSIST_RUNTIME_PROGRESS_ACTIVITY_NAME:
            return None
        if name == PERSIST_RUNTIME_EVENTS_ACTIVITY_NAME:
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
        "call_id": "call_read_1",
        "result": {
            "content": [
                {
                    "type": "text",
                    "text": "Tool read failed: Tool Call Timed Out",
                }
            ],
            "details": {"error": "Tool read failed: Tool Call Timed Out"},
        },
        "is_error": True,
    }
    assert [event.event_type for event in persisted_events] == [
        "tool.call_requested",
        "tool.call_failed",
    ]
    assert persisted_events[1].data == {
        "tool_call_id": "tool_read_1",
        "tool_name": "read",
        "error": "Tool read failed: Tool Call Timed Out",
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
            return _build_prepared_with_managed_custom_tool().as_runtime_turn_prepared()
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            return None
        if name == RUNTIME_ADVANCE_ACTIVITY_NAME:
            advance_inputs.append(args[0].input_json)
            return advance_results.pop(0)
        if name == PERSIST_RUNTIME_PROGRESS_ACTIVITY_NAME:
            return None
        if name == PERSIST_RUNTIME_EVENTS_ACTIVITY_NAME:
            return None
        if name == RUN_TOOL_CALL_ACTIVITY_NAME:
            tool_retry_attempts.append(kwargs["retry_policy"].maximum_attempts)
            tool_timeouts.append(
                (
                    kwargs["start_to_close_timeout"],
                    kwargs["schedule_to_close_timeout"],
                )
            )
            return RuntimeCompletedToolCall(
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
        "call_id": "call_managed_1",
        "result": {"content": [{"type": "text", "text": "ok"}]},
        "is_error": False,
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
            ).as_runtime_turn_prepared()
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            return None
        if name == RUNTIME_ADVANCE_ACTIVITY_NAME:
            return advance_results.pop(0)
        if name == PERSIST_RUNTIME_PROGRESS_ACTIVITY_NAME:
            return None
        if name == RUN_PROVIDER_CALL_ACTIVITY_NAME:
            provider_retry_attempts.append(kwargs["retry_policy"].maximum_attempts)
            provider_timeouts.append(
                (
                    kwargs["start_to_close_timeout"],
                    kwargs["schedule_to_close_timeout"],
                    kwargs["heartbeat_timeout"],
                )
            )
            return RuntimeLlmCallResult(
                kind="assistant_message",
                message_json={
                    "role": "assistant",
                    "content": [{"type": "text", "text": "done"}],
                },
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
            PROVIDER_ACTIVITY_TIMEOUT * 5 + timedelta(seconds=34),
            PROVIDER_ACTIVITY_HEARTBEAT_TIMEOUT,
        )
    ]


@pytest.mark.asyncio
async def test_session_workflow_rolls_back_snapshot_when_llm_activity_times_out() -> (
    None
):
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message()
    previous_snapshot = RuntimeStateRef(object_key="snap-before-turn.json")
    claim_results: list[ClaimedQueuedMessage | None] = [message, None]
    completed_results: list[SessionTurnResult] = []

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        if name == CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME:
            return claim_results.pop(0)
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            return _build_prepared(
                state_ref=previous_snapshot
            ).as_runtime_turn_prepared()
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            return None
        if name == RUNTIME_ADVANCE_ACTIVITY_NAME:
            return _steppable_call_llm()
        if name == PERSIST_RUNTIME_PROGRESS_ACTIVITY_NAME:
            return None
        if name == RUN_PROVIDER_CALL_ACTIVITY_NAME:
            raise _activity_timeout_error(RUN_PROVIDER_CALL_ACTIVITY_NAME)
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
        patch.object(workflow_module.workflow, "logger", MagicMock()),
    ):
        run_result = await workflow_instance.run(
            SessionWorkflowInput(session_id="sess_123", idle_timeout_seconds=1)
        )

    assert run_result == "idle_timeout"
    assert completed_results[0].status == "failed"
    assert completed_results[0].rollback_state_ref == previous_snapshot
    assert completed_results[0].output is not None
    error = completed_results[0].output["error"]
    assert error["activity"] == RUN_PROVIDER_CALL_ACTIVITY_NAME
    assert error["message"] == "LLM Tool Call Timed Out"
    assert error["reason"] == "activity_timeout"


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
            return _build_prepared().as_runtime_turn_prepared()
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            return None
        if name == RUNTIME_ADVANCE_ACTIVITY_NAME:
            return RuntimeAdvanceResult(
                state=RuntimeAdvanceState(
                    session_id="sess_123",
                    message_id="msg_1",
                    attempt=2,
                    state_ref=RuntimeStateRef(object_key="snap.json"),
                ),
                events=(turn_event,),
                next_action_json={"type": "wait_for_user"},
            )
        if name == PERSIST_RUNTIME_PROGRESS_ACTIVITY_NAME:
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
            return _build_prepared().as_runtime_turn_prepared()
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            return None
        if name == RUNTIME_ADVANCE_ACTIVITY_NAME:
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
async def test_session_workflow_shutdown_paths_suspend_sandbox() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    workflow_instance.shutdown()
    suspend = AsyncMock()
    workflow_instance._suspend_session_sandbox_if_present = suspend  # type: ignore[method-assign]

    result = await workflow_instance.run(
        SessionWorkflowInput(session_id="sess_123", idle_timeout_seconds=1)
    )

    assert result == "shutdown"
    suspend.assert_awaited_once()


@pytest.mark.asyncio
async def test_session_workflow_post_wait_shutdown_handles_queued_wake() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    workflow_instance.wake(SessionWorkflowWakeSignal(trigger="manual"))
    workflow_instance._drain_queued_messages = AsyncMock()  # type: ignore[method-assign]
    suspend = AsyncMock()
    workflow_instance._suspend_session_sandbox_if_present = suspend  # type: ignore[method-assign]

    async def wait_condition_side_effect(*args, **kwargs):  # noqa: ANN002, ANN003
        workflow_instance.shutdown()
        return None

    with patch.object(
        workflow_module.workflow,
        "wait_condition",
        AsyncMock(side_effect=wait_condition_side_effect),
    ):
        result = await workflow_instance.run(
            SessionWorkflowInput(session_id="sess_123", idle_timeout_seconds=1)
        )

    assert result == "shutdown"
    workflow_instance._drain_queued_messages.assert_awaited_once()
    suspend.assert_awaited_once()


@pytest.mark.asyncio
async def test_session_workflow_continues_as_new_preserves_task_queues() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message()
    claim_results: list[ClaimedQueuedMessage | None] = [message, None]

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        if name == CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME:
            return claim_results.pop(0)
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            return _build_prepared().as_runtime_turn_prepared()
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            return None
        if name == RUNTIME_ADVANCE_ACTIVITY_NAME:
            return _steppable_completed()
        if name == PERSIST_RUNTIME_PROGRESS_ACTIVITY_NAME:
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
            return _build_prepared().as_runtime_turn_prepared()
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            return None
        if name == RUNTIME_ADVANCE_ACTIVITY_NAME:
            return _steppable_completed()
        if name == PERSIST_RUNTIME_PROGRESS_ACTIVITY_NAME:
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
async def test_complete_processed_message_non_retryable_failure_is_logged() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    workflow_instance._activities = MagicMock()
    workflow_instance._activities.complete_processed_message = AsyncMock(
        side_effect=ApplicationError(
            "message deleted",
            type="SessionNotFoundError",
            non_retryable=True,
        )
    )

    with patch.object(workflow_module.workflow, "logger", MagicMock()) as logger:
        await workflow_instance._complete_processed_message(
            session_id="sess_123",
            message_id="msg_123",
            result=SessionTurnResult(status="completed", output={"parts": []}),
        )

    logger.warning.assert_called_once()


@pytest.mark.asyncio
async def test_suspend_session_sandbox_noops_before_session_and_logs_failures() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    await workflow_instance._suspend_session_sandbox_if_present()

    workflow_instance._session_id = "sess_123"
    workflow_instance._activities = MagicMock()
    workflow_instance._activities.suspend_session_sandbox_if_present = AsyncMock(
        side_effect=RuntimeError("temporarily unavailable")
    )

    with patch.object(workflow_module.workflow, "logger", MagicMock()) as logger:
        await workflow_instance._suspend_session_sandbox_if_present()

    logger.exception.assert_called_once()


async def test_starter_agent_publish_workflow_runs_publish_activity() -> None:
    workflow_instance = starter_workflow_module.StarterAgentPublishWorkflow()
    execute_activity = AsyncMock(return_value="ver_123")

    with patch.object(
        starter_workflow_module.workflow,
        "execute_activity",
        execute_activity,
    ):
        result = await workflow_instance.run(
            StarterAgentPublishWorkflowInput(
                agent_id="agt_123",
                organization_id="org_123",
                user_id="usr_123",
                activity_task_queue="dari-sessions-test",
            )
        )

    assert result == "ver_123"
    execute_activity.assert_awaited_once()
    assert execute_activity.await_args.args[0] == PUBLISH_STARTER_AGENT_ACTIVITY_NAME
    assert execute_activity.await_args.kwargs["args"] == [
        "agt_123",
        "org_123",
        "usr_123",
    ]
    assert execute_activity.await_args.kwargs["task_queue"] == "dari-sessions-test"


async def test_starter_agent_publish_workflow_marks_failure_after_retries() -> None:
    workflow_instance = starter_workflow_module.StarterAgentPublishWorkflow()
    execute_activity = AsyncMock(
        side_effect=[ApplicationError("template build failed"), None]
    )

    with (
        patch.object(
            starter_workflow_module.workflow,
            "execute_activity",
            execute_activity,
        ),
        pytest.raises(ApplicationError, match="template build failed"),
    ):
        await workflow_instance.run(
            StarterAgentPublishWorkflowInput(
                agent_id="agt_123",
                organization_id="org_123",
                user_id="usr_123",
                activity_task_queue="dari-sessions-test",
            )
        )

    assert execute_activity.await_count == 2
    assert execute_activity.await_args_list[1].args[0] == (
        MARK_STARTER_AGENT_PUBLISH_FAILED_ACTIVITY_NAME
    )
    assert execute_activity.await_args_list[1].kwargs["args"] == [
        "agt_123",
        "org_123",
        "template build failed",
    ]
    assert (
        execute_activity.await_args_list[0].kwargs["task_queue"] == "dari-sessions-test"
    )
    assert (
        execute_activity.await_args_list[1].kwargs["task_queue"] == "dari-sessions-test"
    )
