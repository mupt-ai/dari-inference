from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

import app.workflow as workflow_module
from agent_host.contracts import (
    ClaimedQueuedMessage,
    PiCompletedToolCall,
    PiNormalizedAssistantEvent,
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
        manifest_json={"harness": "pi", "sdk": "pi"},
        message_parts=[{"type": "text", "text": "Hello"}],
        version_runtime_metadata_json={"agent_host": {"execution_backend": "worker"}},
        execution_backend_id="execb_123",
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


@pytest.mark.asyncio
async def test_session_workflow_returns_idle_timeout_when_no_signal_arrives() -> None:
    workflow_instance = workflow_module.SessionWorkflow()

    with patch.object(
        workflow_module.workflow,
        "wait_condition",
        AsyncMock(side_effect=TimeoutError),
    ):
        result = await workflow_instance.run(
            SessionWorkflowInput(session_id="sess_123", idle_timeout_seconds=1)
        )

    assert result == "idle_timeout"


@pytest.mark.asyncio
async def test_session_workflow_runs_provider_branch_on_pi_kernel_queue() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message("msg_1")
    prepared = _build_prepared(message.message_id)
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
            return claim_results.pop(0)
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            return prepared
        if name == INITIALIZE_PI_WORKFLOW_STATE_ACTIVITY_NAME:
            assert kwargs["task_queue"] == "dari-pi-kernel-test"
            return initialized
        if name == PERSIST_PI_KERNEL_PROGRESS_ACTIVITY_NAME:
            return None
        if name == STEP_PI_WORKFLOW_STATE_ACTIVITY_NAME:
            step_calls += 1
            assert kwargs["task_queue"] == "dari-pi-kernel-test"
            return after_prepare if step_calls == 1 else completed
        if name == RUN_PI_PROVIDER_CALL_ACTIVITY_NAME:
            return (
                PiNormalizedAssistantEvent(event_json={"type": "start"}),
                PiNormalizedAssistantEvent(
                    event_json={"type": "text_delta", "delta": "hello"}
                ),
            )
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            assert kwargs["args"][2] == completed.terminal_turn_result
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
async def test_session_workflow_runs_tool_branch() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message("msg_1")
    prepared = _build_prepared(message.message_id)
    initialized = PiWorkflowKernelInitializeResult(
        state=_build_kernel_state(),
        next_command_json={"type": "prepare_prompt"},
    )
    after_prepare = PiWorkflowKernelStepResult(
        state=_build_kernel_state(),
        next_action="complete_tool_call",
        tool_execution_requests=(
            PiToolExecutionRequest(
                tool_call_id="tool_1",
                tool_name="read",
                raw_arguments={"filePath": "README.md"},
                args={"filePath": "README.md"},
            ),
        ),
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
            return claim_results.pop(0)
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            return prepared
        if name == INITIALIZE_PI_WORKFLOW_STATE_ACTIVITY_NAME:
            return initialized
        if name == PERSIST_PI_KERNEL_PROGRESS_ACTIVITY_NAME:
            return None
        if name == STEP_PI_WORKFLOW_STATE_ACTIVITY_NAME:
            step_calls += 1
            return after_prepare if step_calls == 1 else completed
        if name == RUN_PI_TOOL_CALL_ACTIVITY_NAME:
            assert kwargs["args"] == [prepared, after_prepare.tool_execution_requests[0]]
            return PiCompletedToolCall(
                tool_call_id="tool_1",
                result={"content": [{"type": "text", "text": "hello"}]},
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
        result = await workflow_instance.run(
            SessionWorkflowInput(session_id="sess_123", idle_timeout_seconds=1)
        )

    assert result == "idle_timeout"
    assert RUN_PI_TOOL_CALL_ACTIVITY_NAME in activity_names


@pytest.mark.asyncio
async def test_session_workflow_shutdown_signal_suspends_sandbox() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    wait_condition = AsyncMock(side_effect=[workflow_instance.shutdown()])

    activity_names: list[str] = []

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        activity_names.append(name)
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
