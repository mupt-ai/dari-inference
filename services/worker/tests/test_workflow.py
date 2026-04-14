from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

import app.workflow as workflow_module
from agent_host.contracts import (
    ClaimedQueuedMessage,
    PiCompletedToolCall,
    PiHostRuntimeState,
    PiNormalizedAssistantEvent,
    PiPreparedProviderRequest,
    PiSandboxSession,
    PiSessionExecutionState,
    PiToolExecutionRequest,
    PiTurnResumeState,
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
    CLOSE_PI_SESSION_EXECUTION_ACTIVITY_NAME,
    COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME,
    INITIALIZE_PI_SESSION_EXECUTION_ACTIVITY_NAME,
    INITIALIZE_PI_WORKFLOW_STATE_ACTIVITY_NAME,
    PERSIST_PI_KERNEL_PROGRESS_ACTIVITY_NAME,
    PREPARE_SESSION_EXECUTION_ACTIVITY_NAME,
    RUN_PI_LLM_CALL_ACTIVITY_NAME,
    RUN_PI_PROVIDER_CALL_ACTIVITY_NAME,
    RUN_PI_STEP_ACTIVITY_NAME,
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


def _build_legacy_state(
    *,
    next_command_type: str,
    pi_next_command_json: dict[str, object] | None = None,
    pending_tool_execution_requests: tuple[PiToolExecutionRequest, ...] = (),
    pending_provider_request: PiPreparedProviderRequest | None = None,
    pending_provider_response_events: tuple[PiNormalizedAssistantEvent, ...] = (),
    terminal_turn_result: SessionTurnResult | None = None,
) -> PiSessionExecutionState:
    return PiSessionExecutionState(
        session_id="sess_123",
        message_id="msg_1",
        attempt=1,
        host_runtime_state=PiHostRuntimeState(session_sandbox_id="ssbx_123"),
        pi_turn_state=PiTurnResumeState(
            pi_loop_state_json={"phase": "awaiting_assistant"},
            pi_next_command_json=pi_next_command_json or {"type": next_command_type},
            pending_tool_execution_requests=pending_tool_execution_requests,
            pending_provider_request=pending_provider_request,
            pending_provider_response_events=pending_provider_response_events,
        ),
        terminal_turn_result=terminal_turn_result,
    )


@pytest.mark.asyncio
async def test_session_workflow_returns_idle_timeout_when_no_signal_arrives() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    activity_names: list[str] = []

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        del args, kwargs
        activity_names.append(name)
        return None

    with (
        patch.object(workflow_module.workflow, "patched", return_value=True),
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
        patch.object(workflow_module.workflow, "patched", return_value=True),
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
async def test_session_workflow_retains_prepared_tool_calls_across_kernel_steps() -> (
    None
):
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message("msg_1")
    prepared = _build_prepared(message.message_id)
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
            return claim_results.pop(0)
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            return prepared
        if name == INITIALIZE_PI_WORKFLOW_STATE_ACTIVITY_NAME:
            return initialized
        if name == PERSIST_PI_KERNEL_PROGRESS_ACTIVITY_NAME:
            return None
        if name == STEP_PI_WORKFLOW_STATE_ACTIVITY_NAME:
            step_calls += 1
            if step_calls == 1:
                return after_prepare
            if step_calls == 2:
                return after_first_tool
            return completed
        if name == RUN_PI_TOOL_CALL_ACTIVITY_NAME:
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
        patch.object(workflow_module.workflow, "patched", return_value=True),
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
async def test_session_workflow_preserves_legacy_activity_history_for_unpatched_runs() -> (
    None
):
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message("msg_1")
    prepared = _build_prepared(message.message_id)
    initialized = _build_legacy_state(next_command_type="prepare_prompt")
    completed = _build_legacy_state(
        next_command_type="completed",
        terminal_turn_result=SessionTurnResult(
            status="completed",
            output={"parts": [{"type": "text", "text": "done"}]},
        ),
    )
    claim_results = [message, None]
    activity_names: list[str] = []

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        activity_names.append(name)
        if name == CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME:
            return claim_results.pop(0)
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            return prepared
        if name == INITIALIZE_PI_SESSION_EXECUTION_ACTIVITY_NAME:
            return initialized
        if name == RUN_PI_STEP_ACTIVITY_NAME:
            assert args == (initialized,)
            return completed
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            assert kwargs["args"][2] == completed.terminal_turn_result
            return message
        if name == CLOSE_PI_SESSION_EXECUTION_ACTIVITY_NAME:
            assert args == (PiSandboxSession(session_sandbox_id="ssbx_123"),)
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
        patch.object(workflow_module.workflow, "patched", return_value=False),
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
    assert activity_names == [
        CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
        PREPARE_SESSION_EXECUTION_ACTIVITY_NAME,
        INITIALIZE_PI_SESSION_EXECUTION_ACTIVITY_NAME,
        RUN_PI_STEP_ACTIVITY_NAME,
        COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME,
        CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
        CLOSE_PI_SESSION_EXECUTION_ACTIVITY_NAME,
    ]


@pytest.mark.asyncio
async def test_session_workflow_shutdown_signal_suspends_sandbox() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    wait_condition = AsyncMock(side_effect=[workflow_instance.shutdown()])

    activity_names: list[str] = []

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        del args, kwargs
        activity_names.append(name)
        return None

    with (
        patch.object(workflow_module.workflow, "patched", return_value=True),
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
async def test_session_workflow_legacy_provider_requests_use_llm_activity() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message("msg_1")
    prepared = _build_prepared(message.message_id)
    provider_request = PiPreparedProviderRequest(
        model_json={"api": "openai-responses"},
        context_json={"messages": []},
        options_json={},
    )
    initialized = _build_legacy_state(next_command_type="prepare_prompt")
    awaiting_provider = _build_legacy_state(
        next_command_type="complete_provider_response",
        pending_provider_request=provider_request,
    )
    completed = _build_legacy_state(
        next_command_type="completed",
        terminal_turn_result=SessionTurnResult(status="completed", output={"ok": True}),
    )
    claim_results = [message, None]
    activity_names: list[str] = []
    step_calls = 0

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        nonlocal step_calls
        activity_names.append(name)
        if name == CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME:
            return claim_results.pop(0)
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            return prepared
        if name == INITIALIZE_PI_SESSION_EXECUTION_ACTIVITY_NAME:
            return initialized
        if name == RUN_PI_STEP_ACTIVITY_NAME:
            step_calls += 1
            return awaiting_provider if step_calls == 1 else completed
        if name == RUN_PI_LLM_CALL_ACTIVITY_NAME:
            return _build_legacy_state(
                next_command_type="complete_provider_response",
                pi_next_command_json={"type": "complete_provider_response"},
                pending_provider_response_events=(
                    PiNormalizedAssistantEvent(event_json={"type": "start"}),
                ),
            )
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            return message
        if name == CLOSE_PI_SESSION_EXECUTION_ACTIVITY_NAME:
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
        patch.object(workflow_module.workflow, "patched", return_value=False),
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
    assert RUN_PI_LLM_CALL_ACTIVITY_NAME in activity_names
