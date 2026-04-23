from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from temporalio.common import RetryPolicy
from temporalio.exceptions import ApplicationError

from app.workflow import session_workflow as workflow_module
from agent_host.contracts import (
    ClaimedQueuedMessage,
    PiCompactionResult,
    PiCompletedToolCall,
    PiNormalizedAssistantEvent,
    PiPreparedCompactionRequest,
    PiPreparedProviderRequest,
    PiToolExecutionRequest,
    PiWorkflowKernelInitializeResult,
    PiWorkflowKernelState,
    PiWorkflowKernelStepResult,
    PiWorkflowSnapshotRef,
    PreparedSessionExecution,
    SessionTurnEvent,
    SessionTurnResult,
    SessionWorkflowInput,
    SessionWorkflowState,
    SessionWorkflowWakeSignal,
)
from app.activity_names import (
    CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
    COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME,
    INITIALIZE_PI_WORKFLOW_STATE_ACTIVITY_NAME,
    PERSIST_PI_KERNEL_PROGRESS_ACTIVITY_NAME,
    PREPARE_SESSION_EXECUTION_ACTIVITY_NAME,
    PROVISION_SESSION_SANDBOX_ACTIVITY_NAME,
    RUN_PI_COMPACTION_ACTIVITY_NAME,
    RUN_PI_PROVIDER_CALL_ACTIVITY_NAME,
    RUN_PI_TOOL_CALL_ACTIVITY_NAME,
    STEP_PI_WORKFLOW_STATE_ACTIVITY_NAME,
    SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME,
)


def _build_message(message_id: str) -> ClaimedQueuedMessage:
    return ClaimedQueuedMessage(
        session_id="sess_123",
        message_id=message_id,
    )


def _build_prepared(message_id: str) -> PreparedSessionExecution:
    return PreparedSessionExecution(
        session_id="sess_123",
        message_id=message_id,
        attempt=1,
        version_id="ver_123",
        message_parts=[{"type": "text", "text": "Hello"}],
        version_runtime_metadata_json={"agent_host": {"execution_backend": "worker"}},
    )


def _build_kernel_state() -> PiWorkflowKernelState:
    return PiWorkflowKernelState(
        session_id="sess_123",
        message_id="msg_1",
        attempt=1,
        snapshot_ref=PiWorkflowSnapshotRef(
            bucket="runtime-state-test",
            object_key="session-runtimes/pi/sess_123/workflow-snapshot.json",
        ),
    )


@pytest.fixture(autouse=True)
def _stub_workflow_patched():
    """workflow.patched raises outside a workflow event loop; stub it true."""
    with patch.object(
        workflow_module.workflow,
        "patched",
        MagicMock(return_value=True),
    ):
        yield


def _assert_retry_policy(
    actual: RetryPolicy,
    expected: RetryPolicy,
) -> None:
    assert actual.initial_interval == expected.initial_interval
    assert actual.backoff_coefficient == expected.backoff_coefficient
    assert actual.maximum_interval == expected.maximum_interval
    assert actual.maximum_attempts == expected.maximum_attempts
    assert actual.non_retryable_error_types == expected.non_retryable_error_types


@pytest.mark.asyncio
async def test_session_workflow_returns_idle_timeout_when_no_signal_arrives() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    activity_names: list[str] = []

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        del args
        activity_names.append(name)
        _assert_retry_policy(
            kwargs["retry_policy"],
            workflow_module.SANDBOX_LIFECYCLE_ACTIVITY_RETRY_POLICY,
        )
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
async def test_session_workflow_runs_provider_branch_on_pi_kernel_queue() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message("msg_1")
    prepared = _build_prepared(message.message_id)
    provisioned = prepared.with_session_sandbox_id("ssbx_123")
    initialized = PiWorkflowKernelInitializeResult(
        state=_build_kernel_state(),
        next_command_json={"type": "prepare_prompt"},
    )
    after_prepare = PiWorkflowKernelStepResult(
        state=_build_kernel_state(),
        next_action="complete_provider_response",
        prepared_provider_request=PiPreparedProviderRequest(
            model_json={
                "id": "gpt-4.1-mini",
                "api": "openai-responses",
                "provider": "openai",
            },
            context_json={"systemPrompt": "You are helpful.", "messages": []},
            options_json={"reasoning": "low"},
        ),
        events=(SessionTurnEvent(event_type="assistant.turn.start", data={}),),
    )
    completed = PiWorkflowKernelStepResult(
        state=_build_kernel_state(),
        next_action="completed",
        terminal_turn_result=SessionTurnResult(
            status="completed",
            output={"parts": [{"type": "text", "text": "done"}]},
        ),
    )
    claim_results = [message, None]
    step_calls = 0
    activity_names: list[str] = []

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        nonlocal step_calls
        activity_names.append(name)
        if name == CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME:
            _assert_retry_policy(
                kwargs["retry_policy"],
                workflow_module.DB_ACTIVITY_RETRY_POLICY,
            )
            return claim_results.pop(0)
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            _assert_retry_policy(
                kwargs["retry_policy"],
                workflow_module.DB_ACTIVITY_RETRY_POLICY,
            )
            return prepared
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            assert kwargs["args"] == [prepared]
            _assert_retry_policy(
                kwargs["retry_policy"],
                workflow_module.SANDBOX_LIFECYCLE_ACTIVITY_RETRY_POLICY,
            )
            return provisioned
        if name == INITIALIZE_PI_WORKFLOW_STATE_ACTIVITY_NAME:
            assert kwargs["task_queue"] == "dari-pi-kernel-test"
            assert kwargs["args"] == [provisioned.as_kernel_initialize_request()]
            _assert_retry_policy(
                kwargs["retry_policy"],
                workflow_module.PI_KERNEL_ACTIVITY_RETRY_POLICY,
            )
            return initialized
        if name == PERSIST_PI_KERNEL_PROGRESS_ACTIVITY_NAME:
            _assert_retry_policy(
                kwargs["retry_policy"],
                workflow_module.DB_ACTIVITY_RETRY_POLICY,
            )
            return None
        if name == STEP_PI_WORKFLOW_STATE_ACTIVITY_NAME:
            step_calls += 1
            assert kwargs["task_queue"] == "dari-pi-kernel-test"
            _assert_retry_policy(
                kwargs["retry_policy"],
                workflow_module.PI_KERNEL_ACTIVITY_RETRY_POLICY,
            )
            return after_prepare if step_calls == 1 else completed
        if name == RUN_PI_PROVIDER_CALL_ACTIVITY_NAME:
            _assert_retry_policy(
                kwargs["retry_policy"],
                workflow_module.SINGLE_ATTEMPT_ACTIVITY_RETRY_POLICY,
            )
            return (
                PiNormalizedAssistantEvent(event_json={"type": "start"}),
                PiNormalizedAssistantEvent(
                    event_json={"type": "text_delta", "delta": "hello"}
                ),
            )
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            assert kwargs["args"][2] == completed.terminal_turn_result
            _assert_retry_policy(
                kwargs["retry_policy"],
                workflow_module.DB_ACTIVITY_RETRY_POLICY,
            )
            return message
        if name == SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME:
            _assert_retry_policy(
                kwargs["retry_policy"],
                workflow_module.SANDBOX_LIFECYCLE_ACTIVITY_RETRY_POLICY,
            )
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
        result = await workflow_instance.run(
            SessionWorkflowInput(
                session_id="sess_123",
                idle_timeout_seconds=1,
                pi_kernel_task_queue="dari-pi-kernel-test",
            )
        )

    assert result == "idle_timeout"
    assert activity_names == [
        CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
        PREPARE_SESSION_EXECUTION_ACTIVITY_NAME,
        PROVISION_SESSION_SANDBOX_ACTIVITY_NAME,
        INITIALIZE_PI_WORKFLOW_STATE_ACTIVITY_NAME,
        PERSIST_PI_KERNEL_PROGRESS_ACTIVITY_NAME,
        STEP_PI_WORKFLOW_STATE_ACTIVITY_NAME,
        PERSIST_PI_KERNEL_PROGRESS_ACTIVITY_NAME,
        RUN_PI_PROVIDER_CALL_ACTIVITY_NAME,
        STEP_PI_WORKFLOW_STATE_ACTIVITY_NAME,
        PERSIST_PI_KERNEL_PROGRESS_ACTIVITY_NAME,
        COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME,
        CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
        SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME,
    ]
    assert workflow_instance.get_state() == SessionWorkflowState(
        session_id="sess_123",
        wake_count=1,
        shutdown_requested=False,
        current_message_id=None,
        processed_message_count=1,
    )


@pytest.mark.asyncio
async def test_session_workflow_retains_prepared_tool_calls_across_kernel_steps() -> (
    None
):
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message("msg_1")
    prepared = _build_prepared(message.message_id)
    provisioned = prepared.with_session_sandbox_id("ssbx_123")
    initialized = PiWorkflowKernelInitializeResult(
        state=_build_kernel_state(),
        next_command_json={"type": "prepare_prompt"},
    )
    first_request = PiToolExecutionRequest(
        tool_call_id="tool_1",
        tool_name="read",
        raw_arguments={"filePath": "README.md"},
        args={"filePath": "README.md"},
    )
    second_request = PiToolExecutionRequest(
        tool_call_id="tool_2",
        tool_name="read",
        raw_arguments={"filePath": "CHANGELOG.md"},
        args={"filePath": "CHANGELOG.md"},
    )
    after_prepare = PiWorkflowKernelStepResult(
        state=_build_kernel_state(),
        next_action="complete_tool_call",
        tool_execution_requests=(first_request, second_request),
    )
    after_first_tool = PiWorkflowKernelStepResult(
        state=_build_kernel_state(),
        next_action="complete_tool_call",
    )
    completed = PiWorkflowKernelStepResult(
        state=_build_kernel_state(),
        next_action="completed",
        terminal_turn_result=SessionTurnResult(
            status="completed",
            output={"parts": [{"type": "text", "text": "done"}]},
        ),
    )
    claim_results = [message, None]
    step_calls = 0
    tool_calls: list[PiToolExecutionRequest] = []
    activity_names: list[str] = []

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        nonlocal step_calls
        activity_names.append(name)
        if name == CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME:
            _assert_retry_policy(
                kwargs["retry_policy"],
                workflow_module.DB_ACTIVITY_RETRY_POLICY,
            )
            return claim_results.pop(0)
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            _assert_retry_policy(
                kwargs["retry_policy"],
                workflow_module.DB_ACTIVITY_RETRY_POLICY,
            )
            return prepared
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            assert kwargs["args"] == [prepared]
            _assert_retry_policy(
                kwargs["retry_policy"],
                workflow_module.SANDBOX_LIFECYCLE_ACTIVITY_RETRY_POLICY,
            )
            return provisioned
        if name == INITIALIZE_PI_WORKFLOW_STATE_ACTIVITY_NAME:
            assert kwargs["args"] == [provisioned.as_kernel_initialize_request()]
            _assert_retry_policy(
                kwargs["retry_policy"],
                workflow_module.PI_KERNEL_ACTIVITY_RETRY_POLICY,
            )
            return initialized
        if name == PERSIST_PI_KERNEL_PROGRESS_ACTIVITY_NAME:
            _assert_retry_policy(
                kwargs["retry_policy"],
                workflow_module.DB_ACTIVITY_RETRY_POLICY,
            )
            return None
        if name == STEP_PI_WORKFLOW_STATE_ACTIVITY_NAME:
            step_calls += 1
            _assert_retry_policy(
                kwargs["retry_policy"],
                workflow_module.PI_KERNEL_ACTIVITY_RETRY_POLICY,
            )
            if step_calls == 1:
                return after_prepare
            if step_calls == 2:
                return after_first_tool
            return completed
        if name == RUN_PI_TOOL_CALL_ACTIVITY_NAME:
            assert kwargs["args"][0] == provisioned
            _assert_retry_policy(
                kwargs["retry_policy"],
                workflow_module.SINGLE_ATTEMPT_ACTIVITY_RETRY_POLICY,
            )
            tool_request = kwargs["args"][1]
            tool_calls.append(tool_request)
            return PiCompletedToolCall(
                tool_call_id=tool_request.tool_call_id,
                result={
                    "content": [{"type": "text", "text": tool_request.tool_call_id}]
                },
                is_error=False,
            )
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            _assert_retry_policy(
                kwargs["retry_policy"],
                workflow_module.DB_ACTIVITY_RETRY_POLICY,
            )
            return message
        if name == SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME:
            _assert_retry_policy(
                kwargs["retry_policy"],
                workflow_module.SANDBOX_LIFECYCLE_ACTIVITY_RETRY_POLICY,
            )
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
        result = await workflow_instance.run(
            SessionWorkflowInput(session_id="sess_123", idle_timeout_seconds=1)
        )

    assert result == "idle_timeout"
    assert tool_calls == [first_request, second_request]
    assert RUN_PI_TOOL_CALL_ACTIVITY_NAME in activity_names


@pytest.mark.asyncio
async def test_session_workflow_shutdown_signal_suspends_sandbox() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    wait_condition = AsyncMock(side_effect=[workflow_instance.shutdown()])

    activity_names: list[str] = []

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        del args
        activity_names.append(name)
        _assert_retry_policy(
            kwargs["retry_policy"],
            workflow_module.SANDBOX_LIFECYCLE_ACTIVITY_RETRY_POLICY,
        )
        return None

    with (
        patch.object(workflow_module.workflow, "wait_condition", wait_condition),
        patch.object(
            workflow_module.workflow,
            "execute_activity",
            AsyncMock(side_effect=execute_activity),
        ),
    ):
        result = await workflow_instance.run(
            SessionWorkflowInput(session_id="sess_123", idle_timeout_seconds=1)
        )

    assert result == "shutdown"
    assert activity_names == [SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME]


@pytest.mark.asyncio
async def test_session_workflow_complete_compaction_uses_single_attempt_retry() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    request = PiPreparedCompactionRequest(
        model_json={
            "id": "gpt-4.1-mini",
            "api": "openai-responses",
            "provider": "openai",
        },
        context_json={"messages": []},
        options_json={"reasoning": "low"},
    )

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        del args
        assert name == RUN_PI_COMPACTION_ACTIVITY_NAME
        _assert_retry_policy(
            kwargs["retry_policy"],
            workflow_module.SINGLE_ATTEMPT_ACTIVITY_RETRY_POLICY,
        )
        return PiCompactionResult(result_json={"summary": "compact"})

    with patch.object(
        workflow_module.workflow,
        "execute_activity",
        AsyncMock(side_effect=execute_activity),
    ):
        result = await workflow_instance._complete_compaction(
            session_id="sess_123",
            request=request,
        )

    assert result == {
        "type": "complete_compaction",
        "result": {"summary": "compact"},
    }


def _completed_step_result() -> PiWorkflowKernelStepResult:
    return PiWorkflowKernelStepResult(
        state=_build_kernel_state(),
        next_action="completed",
        terminal_turn_result=SessionTurnResult(
            status="completed",
            output={"parts": [{"type": "text", "text": "done"}]},
        ),
    )


def _build_turn_activity_stub(
    message: ClaimedQueuedMessage,
    *,
    claim_results: list[ClaimedQueuedMessage | None],
):
    prepared = _build_prepared(message.message_id)
    provisioned = prepared.with_session_sandbox_id("ssbx_123")
    initialized = PiWorkflowKernelInitializeResult(
        state=_build_kernel_state(),
        next_command_json={"type": "prepare_prompt"},
    )
    completed = _completed_step_result()

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        del args, kwargs
        if name == CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME:
            return claim_results.pop(0)
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            return prepared
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            return provisioned
        if name == INITIALIZE_PI_WORKFLOW_STATE_ACTIVITY_NAME:
            return initialized
        if name == PERSIST_PI_KERNEL_PROGRESS_ACTIVITY_NAME:
            return None
        if name == STEP_PI_WORKFLOW_STATE_ACTIVITY_NAME:
            return completed
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            return message
        if name == SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME:
            return None
        raise AssertionError(f"Unexpected activity {name!r}")

    return execute_activity


class _ContinueAsNewSentinel(Exception):
    """Synthetic signal that a patched continue_as_new was invoked."""


@pytest.mark.asyncio
async def test_session_workflow_continues_as_new_after_max_messages() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message("msg_1")
    claim_results: list[ClaimedQueuedMessage | None] = [message, None]
    execute_activity = _build_turn_activity_stub(message, claim_results=claim_results)

    wait_calls = 0

    async def wait_condition_side_effect(*args, **kwargs):  # noqa: ANN002, ANN003
        nonlocal wait_calls
        wait_calls += 1
        if wait_calls == 1:
            workflow_instance.wake(SessionWorkflowWakeSignal(trigger="manual"))
            return None
        raise TimeoutError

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
                pi_kernel_task_queue="dari-pi-kernel-test",
                continue_as_new_after_messages=1,
            )
        )

    assert len(continue_calls) == 1
    rotated = continue_calls[0]
    assert rotated.session_id == "sess_123"
    assert rotated.idle_timeout_seconds == 7
    assert rotated.pi_kernel_task_queue == "dari-pi-kernel-test"
    assert rotated.continue_as_new_after_messages == 1
    assert workflow_instance.get_state().processed_message_count == 1


@pytest.mark.asyncio
async def test_session_workflow_does_not_continue_as_new_below_threshold() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message("msg_1")
    claim_results: list[ClaimedQueuedMessage | None] = [message, None]
    execute_activity = _build_turn_activity_stub(message, claim_results=claim_results)

    wait_calls = 0

    async def wait_condition_side_effect(*args, **kwargs):  # noqa: ANN002, ANN003
        nonlocal wait_calls
        wait_calls += 1
        if wait_calls == 1:
            workflow_instance.wake(SessionWorkflowWakeSignal(trigger="manual"))
            return None
        raise TimeoutError

    continue_as_new_mock = MagicMock()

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
            continue_as_new_mock,
        ),
    ):
        result = await workflow_instance.run(
            SessionWorkflowInput(
                session_id="sess_123",
                idle_timeout_seconds=1,
                pi_kernel_task_queue="dari-pi-kernel-test",
                continue_as_new_after_messages=100,
            )
        )

    assert result == "idle_timeout"
    continue_as_new_mock.assert_not_called()
    assert workflow_instance.get_state().processed_message_count == 1


@pytest.mark.asyncio
async def test_session_workflow_skips_continue_as_new_when_patch_inactive() -> None:
    """Old in-flight runs (before the patch) must not rotate via continue_as_new."""
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message("msg_1")
    claim_results: list[ClaimedQueuedMessage | None] = [message, None]
    execute_activity = _build_turn_activity_stub(message, claim_results=claim_results)

    wait_calls = 0

    async def wait_condition_side_effect(*args, **kwargs):  # noqa: ANN002, ANN003
        nonlocal wait_calls
        wait_calls += 1
        if wait_calls == 1:
            workflow_instance.wake(SessionWorkflowWakeSignal(trigger="manual"))
            return None
        raise TimeoutError

    continue_as_new_mock = MagicMock()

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
            continue_as_new_mock,
        ),
        patch.object(
            workflow_module.workflow,
            "patched",
            MagicMock(return_value=False),
        ),
    ):
        result = await workflow_instance.run(
            SessionWorkflowInput(
                session_id="sess_123",
                idle_timeout_seconds=1,
                pi_kernel_task_queue="dari-pi-kernel-test",
                continue_as_new_after_messages=1,
            )
        )

    assert result == "idle_timeout"
    continue_as_new_mock.assert_not_called()


@pytest.mark.asyncio
async def test_schedule_to_close_timeout_is_set_on_every_activity() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message("msg_1")
    claim_results: list[ClaimedQueuedMessage | None] = [message, None]
    turn_activity_stub = _build_turn_activity_stub(message, claim_results=claim_results)
    observed: list[tuple[str, dict]] = []

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        observed.append((name, kwargs))
        return await turn_activity_stub(name, *args, **kwargs)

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
            SessionWorkflowInput(
                session_id="sess_123",
                idle_timeout_seconds=1,
                pi_kernel_task_queue="dari-pi-kernel-test",
                continue_as_new_after_messages=100,
            )
        )

    assert observed, "expected at least one activity invocation"
    for name, kwargs in observed:
        assert "schedule_to_close_timeout" in kwargs, (
            f"{name} missing schedule_to_close_timeout"
        )
        assert kwargs["schedule_to_close_timeout"] > kwargs["start_to_close_timeout"]


@pytest.mark.asyncio
async def test_turn_failure_classifies_application_error_non_retryable() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message("msg_1")
    prepared = _build_prepared(message.message_id)
    provisioned = prepared.with_session_sandbox_id("ssbx_123")
    initialized = PiWorkflowKernelInitializeResult(
        state=_build_kernel_state(),
        next_command_json={"type": "prepare_prompt"},
    )
    after_prepare = PiWorkflowKernelStepResult(
        state=_build_kernel_state(),
        next_action="complete_provider_response",
        prepared_provider_request=PiPreparedProviderRequest(
            model_json={"id": "x", "api": "y", "provider": "z"},
            context_json={},
            options_json={},
        ),
    )
    claim_results: list[ClaimedQueuedMessage | None] = [message, None]
    captured_result: list[SessionTurnResult] = []
    step_calls = 0

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        nonlocal step_calls
        if name == CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME:
            return claim_results.pop(0)
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            return prepared
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            return provisioned
        if name == INITIALIZE_PI_WORKFLOW_STATE_ACTIVITY_NAME:
            return initialized
        if name == PERSIST_PI_KERNEL_PROGRESS_ACTIVITY_NAME:
            return None
        if name == STEP_PI_WORKFLOW_STATE_ACTIVITY_NAME:
            step_calls += 1
            return after_prepare
        if name == RUN_PI_PROVIDER_CALL_ACTIVITY_NAME:
            raise ApplicationError("bad input", non_retryable=True)
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            captured_result.append(kwargs["args"][2])
            return None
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
        await workflow_instance.run(
            SessionWorkflowInput(
                session_id="sess_123",
                idle_timeout_seconds=1,
                pi_kernel_task_queue="dari-pi-kernel-test",
                continue_as_new_after_messages=100,
            )
        )

    assert captured_result, "expected complete_processed_message to be invoked"
    failure = captured_result[0]
    assert failure.status == "failed"
    assert failure.output is not None
    error = failure.output["error"]
    assert error["type"] == "ApplicationError"
    assert error["non_retryable"] is True


@pytest.mark.asyncio
async def test_programming_errors_propagate_out_of_turn() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message("msg_1")
    prepared = _build_prepared(message.message_id)
    claim_results: list[ClaimedQueuedMessage | None] = [message, None]

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        del args, kwargs
        if name == CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME:
            return claim_results.pop(0)
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            raise TypeError("programmer error")
        if name == SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME:
            return None
        return prepared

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
        pytest.raises(TypeError, match="programmer error"),
    ):
        await workflow_instance.run(
            SessionWorkflowInput(
                session_id="sess_123",
                idle_timeout_seconds=1,
                pi_kernel_task_queue="dari-pi-kernel-test",
                continue_as_new_after_messages=100,
            )
        )


@pytest.mark.asyncio
async def test_sandbox_suspend_failure_is_logged_and_swallowed() -> None:
    workflow_instance = workflow_module.SessionWorkflow()

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        del args, kwargs
        if name == SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME:
            raise RuntimeError("sandbox unreachable")
        raise AssertionError(f"Unexpected activity {name!r}")

    logger_mock = MagicMock()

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
        patch.object(workflow_module.workflow, "logger", logger_mock),
    ):
        result = await workflow_instance.run(
            SessionWorkflowInput(
                session_id="sess_123",
                idle_timeout_seconds=1,
            )
        )

    assert result == "idle_timeout"
    logger_mock.exception.assert_called_once()
    call_args, _ = logger_mock.exception.call_args
    assert call_args[0] == "session_sandbox_suspend_failed"


@pytest.mark.asyncio
async def test_complete_processed_message_non_retryable_is_logged_and_skipped() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message("msg_1")
    prepared = _build_prepared(message.message_id)
    provisioned = prepared.with_session_sandbox_id("ssbx_123")
    initialized = PiWorkflowKernelInitializeResult(
        state=_build_kernel_state(),
        next_command_json={"type": "prepare_prompt"},
    )
    terminal_step = PiWorkflowKernelStepResult(
        state=_build_kernel_state(),
        next_action="completed",
        terminal_turn_result=SessionTurnResult(status="completed", output={}),
    )
    claim_results: list[ClaimedQueuedMessage | None] = [message, None]

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        del args
        if name == CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME:
            return claim_results.pop(0)
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            return prepared
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            return provisioned
        if name == INITIALIZE_PI_WORKFLOW_STATE_ACTIVITY_NAME:
            return initialized
        if name == PERSIST_PI_KERNEL_PROGRESS_ACTIVITY_NAME:
            return None
        if name == STEP_PI_WORKFLOW_STATE_ACTIVITY_NAME:
            return terminal_step
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            raise ApplicationError(
                "Unknown session 'sess_123'.",
                type="SessionNotFoundError",
                non_retryable=True,
            )
        if name == SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME:
            return None
        raise AssertionError(f"Unexpected activity {name!r} (kwargs={kwargs})")

    logger_mock = MagicMock()
    wait_calls = 0

    async def wait_condition_side_effect(*args, **kwargs):  # noqa: ANN002, ANN003
        del args, kwargs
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
        patch.object(workflow_module.workflow, "logger", logger_mock),
    ):
        result = await workflow_instance.run(
            SessionWorkflowInput(
                session_id="sess_123",
                idle_timeout_seconds=1,
                pi_kernel_task_queue="dari-pi-kernel-test",
                continue_as_new_after_messages=100,
            )
        )

    assert result == "idle_timeout"
    logger_mock.warning.assert_called_once()
    call_args, _ = logger_mock.warning.call_args
    assert call_args[0] == "complete_processed_message_user_error"


@pytest.mark.asyncio
async def test_complete_processed_message_retryable_failure_propagates() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message("msg_1")
    prepared = _build_prepared(message.message_id)
    provisioned = prepared.with_session_sandbox_id("ssbx_123")
    initialized = PiWorkflowKernelInitializeResult(
        state=_build_kernel_state(),
        next_command_json={"type": "prepare_prompt"},
    )
    terminal_step = PiWorkflowKernelStepResult(
        state=_build_kernel_state(),
        next_action="completed",
        terminal_turn_result=SessionTurnResult(status="completed", output={}),
    )
    claim_results: list[ClaimedQueuedMessage | None] = [message, None]

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        del args, kwargs
        if name == CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME:
            return claim_results.pop(0)
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            return prepared
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            return provisioned
        if name == INITIALIZE_PI_WORKFLOW_STATE_ACTIVITY_NAME:
            return initialized
        if name == PERSIST_PI_KERNEL_PROGRESS_ACTIVITY_NAME:
            return None
        if name == STEP_PI_WORKFLOW_STATE_ACTIVITY_NAME:
            return terminal_step
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            raise ApplicationError("db unreachable", non_retryable=False)
        return None

    async def wait_condition_side_effect(*args, **kwargs):  # noqa: ANN002, ANN003
        del args, kwargs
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
        patch.object(workflow_module.workflow, "logger", MagicMock()),
        pytest.raises(ApplicationError, match="db unreachable"),
    ):
        await workflow_instance.run(
            SessionWorkflowInput(
                session_id="sess_123",
                idle_timeout_seconds=1,
                pi_kernel_task_queue="dari-pi-kernel-test",
                continue_as_new_after_messages=100,
            )
        )


def test_is_non_retryable_failure_walks_cause_chain() -> None:
    inner = ApplicationError("user fault", non_retryable=True)
    outer = RuntimeError("Activity task failed")
    outer.__cause__ = inner
    assert workflow_module._is_non_retryable_failure(outer) is True
    assert (
        workflow_module._is_non_retryable_failure(
            ApplicationError("transient", non_retryable=False)
        )
        is False
    )
    assert workflow_module._is_non_retryable_failure(TypeError("programmer")) is False


def test_extract_failure_error_unwraps_activity_cause_chain() -> None:
    inner = ApplicationError(
        "Managed PI runtime model anthropic/claude-sonnet-4.6 "
        "does not support image input.",
        type="Error",
        non_retryable=False,
    )
    outer = RuntimeError("Activity task failed")
    outer.__cause__ = inner

    payload = workflow_module._extract_failure_error(outer)

    assert payload["type"] == "Error"
    assert payload["message"] == (
        "Managed PI runtime model anthropic/claude-sonnet-4.6 "
        "does not support image input."
    )
    assert payload["non_retryable"] is False
    assert "cause_chain" in payload


def test_extract_failure_error_plain_application_error() -> None:
    exc = ApplicationError("bad input", non_retryable=True)

    payload = workflow_module._extract_failure_error(exc)

    assert payload == {
        "type": "ApplicationError",
        "message": "bad input",
        "non_retryable": True,
    }
