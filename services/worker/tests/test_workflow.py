from __future__ import annotations

from typing import get_type_hints
from unittest.mock import AsyncMock, patch

import pytest
from temporalio.converter import default as default_data_converter

import app.workflow as workflow_module
from agent_host.contracts import (
    ClaimedQueuedMessage,
    PiHostRuntimeState,
    PiNormalizedAssistantEvent,
    PiPreparedProviderRequest,
    PiSandboxSession,
    PiSessionExecutionState,
    PiTurnResumeState,
    PiToolExecutionRequest,
    PreparedSessionExecution,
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
    PREPARE_SESSION_EXECUTION_ACTIVITY_NAME,
    RUN_PI_LLM_CALL_ACTIVITY_NAME,
    RUN_PI_STEP_ACTIVITY_NAME,
    RUN_PI_TOOL_CALL_ACTIVITY_NAME,
)


def test_pi_turn_resume_state_type_hints_resolve_in_workflow_module() -> None:
    hints = get_type_hints(
        PiTurnResumeState,
        globalns=workflow_module.__dict__,
    )

    assert (
        hints["pending_tool_execution_requests"] == tuple[PiToolExecutionRequest, ...]
    )
    assert hints["pending_provider_request"] == PiPreparedProviderRequest | None
    assert (
        hints["pending_provider_response_events"]
        == tuple[PiNormalizedAssistantEvent, ...]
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
        version_runtime_metadata_json={"image": "gcr.io/dari/agent@sha256:123"},
        execution_backend_id="execb_123",
    )


def _build_state(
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
        host_runtime_state=PiHostRuntimeState(
            session_sandbox_id="ssbx_123",
        ),
        pi_turn_state=PiTurnResumeState(
            pi_loop_state_json={
                "phase": "awaiting_assistant",
                "terminalStatus": "running",
            },
            pi_next_command_json=pi_next_command_json or {"type": next_command_type},
            pending_tool_execution_requests=pending_tool_execution_requests,
            pending_provider_request=pending_provider_request,
            pending_provider_response_events=pending_provider_response_events,
        ),
        terminal_turn_result=terminal_turn_result,
    )


def _assert_initialize_activity_kwargs(
    kwargs: dict[str, object],
    prepared: PreparedSessionExecution,
) -> None:
    assert kwargs["args"] == [prepared]
    assert kwargs["result_type"] is PiSessionExecutionState
    retry_policy = kwargs["retry_policy"]
    assert retry_policy == workflow_module.PI_INITIALIZE_ACTIVITY_RETRY_POLICY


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
async def test_session_workflow_drains_messages_after_wake_signal() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message("msg_1")
    prepared = _build_prepared(message.message_id)
    initialized = _build_state(next_command_type="prepare_prompt")
    stepped = _build_state(
        next_command_type="completed",
        terminal_turn_result=SessionTurnResult(
            status="completed",
            output={"parts": [{"type": "text", "text": "done"}]},
        ),
    )
    activity_names: list[str] = []
    claim_calls = 0

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        nonlocal claim_calls
        activity_names.append(name)
        if name == CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME:
            claim_calls += 1
            assert args == ("sess_123",)
            assert kwargs["result_type"] is ClaimedQueuedMessage
            return message if claim_calls == 1 else None
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            assert kwargs["args"] == ["sess_123", message.message_id]
            assert kwargs["result_type"] is PreparedSessionExecution
            return prepared
        if name == INITIALIZE_PI_SESSION_EXECUTION_ACTIVITY_NAME:
            _assert_initialize_activity_kwargs(kwargs, prepared)
            return initialized
        if name == RUN_PI_STEP_ACTIVITY_NAME:
            assert args == (initialized,)
            assert kwargs["result_type"] is PiSessionExecutionState
            return stepped
        if name == CLOSE_PI_SESSION_EXECUTION_ACTIVITY_NAME:
            assert args == (
                PiSandboxSession(
                    session_sandbox_id="ssbx_123",
                ),
            )
            return None
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            assert kwargs["args"] == [
                "sess_123",
                message.message_id,
                stepped.terminal_turn_result,
            ]
            return message
        raise AssertionError(f"Unexpected activity {name!r}")

    wait_calls = 0

    async def wait_condition_side_effect(*args, **kwargs):  # noqa: ANN002, ANN003
        nonlocal wait_calls
        wait_calls += 1
        if wait_calls == 1:
            workflow_instance.wake(SessionWorkflowWakeSignal(trigger="manual"))
            return None
        raise TimeoutError

    wait_condition = AsyncMock(side_effect=wait_condition_side_effect)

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
    assert workflow_instance.get_state() == SessionWorkflowState(
        session_id="sess_123",
        wake_count=1,
        shutdown_requested=False,
        current_message_id=None,
        processed_message_count=1,
    )


@pytest.mark.asyncio
async def test_session_workflow_drains_messages_when_signal_arrives_before_run() -> (
    None
):
    workflow_instance = workflow_module.SessionWorkflow()
    workflow_instance.wake(SessionWorkflowWakeSignal(trigger="message_enqueued"))

    message = _build_message("msg_1")
    prepared = _build_prepared(message.message_id)
    initialized = _build_state(next_command_type="prepare_prompt")
    completed = _build_state(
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
            _assert_initialize_activity_kwargs(kwargs, prepared)
            return initialized
        if name == RUN_PI_STEP_ACTIVITY_NAME:
            assert args == (initialized,)
            return completed
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            assert kwargs["args"][2] == completed.terminal_turn_result
            return message
        if name == CLOSE_PI_SESSION_EXECUTION_ACTIVITY_NAME:
            assert args == (
                PiSandboxSession(
                    session_sandbox_id="ssbx_123",
                ),
            )
            return None
        raise AssertionError(f"Unexpected activity {name!r}")

    with (
        patch.object(
            workflow_module.workflow,
            "wait_condition",
            AsyncMock(side_effect=TimeoutError),
        ) as wait_condition,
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
    assert wait_condition.await_count == 1
    assert activity_names == [
        CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
        PREPARE_SESSION_EXECUTION_ACTIVITY_NAME,
        INITIALIZE_PI_SESSION_EXECUTION_ACTIVITY_NAME,
        RUN_PI_STEP_ACTIVITY_NAME,
        COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME,
        CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
        CLOSE_PI_SESSION_EXECUTION_ACTIVITY_NAME,
    ]
    assert workflow_instance.get_state() == SessionWorkflowState(
        session_id="sess_123",
        wake_count=1,
        shutdown_requested=False,
        current_message_id=None,
        processed_message_count=1,
    )


@pytest.mark.asyncio
async def test_session_workflow_runs_tool_activity_when_pi_requests_tool_result() -> (
    None
):
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message("msg_1")
    prepared = _build_prepared(message.message_id)
    initialized = _build_state(next_command_type="prepare_prompt")
    after_prepare = _build_state(
        next_command_type="complete_tool_call",
        pending_tool_execution_requests=(
            PiToolExecutionRequest(
                tool_call_id="tool_1",
                tool_name="read",
                raw_arguments={"filePath": "README.md"},
                args={"filePath": "README.md"},
            ),
        ),
    )
    after_tool = _build_state(
        next_command_type="complete_tool_call",
        pi_next_command_json={
            "type": "complete_tool_call",
            "toolCallId": "tool_1",
            "result": {"content": [{"type": "text", "text": "hello"}]},
            "isError": False,
        },
    )
    completed = _build_state(
        next_command_type="completed",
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
        if name == INITIALIZE_PI_SESSION_EXECUTION_ACTIVITY_NAME:
            _assert_initialize_activity_kwargs(kwargs, prepared)
            return initialized
        if name == RUN_PI_STEP_ACTIVITY_NAME:
            step_calls += 1
            if step_calls == 1:
                assert args == (initialized,)
                return after_prepare
            assert args == (after_tool,)
            return completed
        if name == RUN_PI_TOOL_CALL_ACTIVITY_NAME:
            assert args == (after_prepare,)
            return after_tool
        if name == CLOSE_PI_SESSION_EXECUTION_ACTIVITY_NAME:
            assert args == (
                PiSandboxSession(
                    session_sandbox_id="ssbx_123",
                ),
            )
            return None
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            assert kwargs["args"][2] == completed.terminal_turn_result
            return message
        raise AssertionError(f"Unexpected activity {name!r}")

    wait_calls = 0

    async def wait_condition_side_effect(*args, **kwargs):  # noqa: ANN002, ANN003
        nonlocal wait_calls
        wait_calls += 1
        if wait_calls == 1:
            workflow_instance.wake(SessionWorkflowWakeSignal(trigger="manual"))
            return None
        raise TimeoutError

    wait_condition = AsyncMock(side_effect=wait_condition_side_effect)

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

    assert result == "idle_timeout"
    assert activity_names == [
        CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
        PREPARE_SESSION_EXECUTION_ACTIVITY_NAME,
        INITIALIZE_PI_SESSION_EXECUTION_ACTIVITY_NAME,
        RUN_PI_STEP_ACTIVITY_NAME,
        RUN_PI_TOOL_CALL_ACTIVITY_NAME,
        RUN_PI_STEP_ACTIVITY_NAME,
        COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME,
        CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
        CLOSE_PI_SESSION_EXECUTION_ACTIVITY_NAME,
    ]


@pytest.mark.asyncio
async def test_session_workflow_runs_llm_activity_when_pi_requests_provider_response() -> (
    None
):
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message("msg_1")
    prepared = _build_prepared(message.message_id)
    initialized = _build_state(next_command_type="prepare_prompt")
    after_prepare = _build_state(
        next_command_type="complete_provider_response",
        pending_provider_request=PiPreparedProviderRequest(
            model_json={
                "id": "gpt-4.1-mini",
                "api": "openai-responses",
                "provider": "openai",
                "baseUrl": "https://api.openai.com/v1",
            },
            context_json={"systemPrompt": "You are helpful.", "messages": []},
            options_json={"reasoning": "low"},
        ),
    )
    after_llm = _build_state(
        next_command_type="complete_provider_response",
        pending_provider_response_events=(
            PiNormalizedAssistantEvent(event_json={"type": "start"}),
            PiNormalizedAssistantEvent(
                event_json={"type": "text_start", "contentIndex": 0}
            ),
            PiNormalizedAssistantEvent(
                event_json={
                    "type": "text_delta",
                    "contentIndex": 0,
                    "delta": "hello",
                }
            ),
            PiNormalizedAssistantEvent(
                event_json={"type": "text_end", "contentIndex": 0}
            ),
            PiNormalizedAssistantEvent(
                event_json={
                    "type": "done",
                    "reason": "stop",
                    "usage": {
                        "input": 1,
                        "output": 1,
                        "cacheRead": 0,
                        "cacheWrite": 0,
                        "totalTokens": 2,
                        "cost": {
                            "input": 0,
                            "output": 0,
                            "cacheRead": 0,
                            "cacheWrite": 0,
                            "total": 0,
                        },
                    },
                }
            ),
        ),
    )
    completed = _build_state(
        next_command_type="completed",
        terminal_turn_result=SessionTurnResult(
            status="completed",
            output={"parts": [{"type": "text", "text": "hello"}]},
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
        if name == INITIALIZE_PI_SESSION_EXECUTION_ACTIVITY_NAME:
            _assert_initialize_activity_kwargs(kwargs, prepared)
            return initialized
        if name == RUN_PI_STEP_ACTIVITY_NAME:
            step_calls += 1
            if step_calls == 1:
                assert args == (initialized,)
                return after_prepare
            assert args == (after_llm,)
            return completed
        if name == RUN_PI_LLM_CALL_ACTIVITY_NAME:
            assert args == (after_prepare,)
            return after_llm
        if name == CLOSE_PI_SESSION_EXECUTION_ACTIVITY_NAME:
            assert args == (
                PiSandboxSession(
                    session_sandbox_id="ssbx_123",
                ),
            )
            return None
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            assert kwargs["args"][2] == completed.terminal_turn_result
            return message
        raise AssertionError(f"Unexpected activity {name!r}")

    wait_calls = 0

    async def wait_condition_side_effect(*args, **kwargs):  # noqa: ANN002, ANN003
        nonlocal wait_calls
        wait_calls += 1
        if wait_calls == 1:
            workflow_instance.wake(SessionWorkflowWakeSignal(trigger="manual"))
            return None
        raise TimeoutError

    wait_condition = AsyncMock(side_effect=wait_condition_side_effect)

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

    assert result == "idle_timeout"
    assert activity_names == [
        CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
        PREPARE_SESSION_EXECUTION_ACTIVITY_NAME,
        INITIALIZE_PI_SESSION_EXECUTION_ACTIVITY_NAME,
        RUN_PI_STEP_ACTIVITY_NAME,
        RUN_PI_LLM_CALL_ACTIVITY_NAME,
        RUN_PI_STEP_ACTIVITY_NAME,
        COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME,
        CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
        CLOSE_PI_SESSION_EXECUTION_ACTIVITY_NAME,
    ]


@pytest.mark.asyncio
async def test_session_workflow_redrains_when_wake_arrives_during_drain() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    first_message = _build_message("msg_1")
    second_message = _build_message("msg_2")
    first_prepared = _build_prepared(first_message.message_id)
    second_prepared = _build_prepared(second_message.message_id)
    initialized = _build_state(next_command_type="prepare_prompt")
    first_result_state = _build_state(
        next_command_type="completed",
        terminal_turn_result=SessionTurnResult(
            status="completed",
            output={"parts": [{"type": "text", "text": "first"}]},
        ),
    )
    second_result_state = _build_state(
        next_command_type="completed",
        terminal_turn_result=SessionTurnResult(
            status="completed",
            output={"parts": [{"type": "text", "text": "second"}]},
        ),
    )
    claim_results = [first_message, None, second_message, None]
    activity_names: list[str] = []
    run_calls = 0

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        nonlocal run_calls
        activity_names.append(name)
        if name == CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME:
            return claim_results.pop(0)
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            return (
                first_prepared
                if kwargs["args"][1] == first_message.message_id
                else second_prepared
            )
        if name == INITIALIZE_PI_SESSION_EXECUTION_ACTIVITY_NAME:
            expected_prepared = (
                first_prepared
                if kwargs["args"][0].message_id == first_message.message_id
                else second_prepared
            )
            _assert_initialize_activity_kwargs(kwargs, expected_prepared)
            return initialized
        if name == RUN_PI_STEP_ACTIVITY_NAME:
            run_calls += 1
            if run_calls == 1:
                workflow_instance.wake(
                    SessionWorkflowWakeSignal(trigger="message_enqueued")
                )
                return first_result_state
            return second_result_state
        if name == CLOSE_PI_SESSION_EXECUTION_ACTIVITY_NAME:
            assert args == (
                PiSandboxSession(
                    session_sandbox_id="ssbx_123",
                ),
            )
            return None
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            return (
                first_message
                if kwargs["args"][1] == first_message.message_id
                else second_message
            )
        raise AssertionError(f"Unexpected activity {name!r}")

    wait_calls = 0

    async def wait_condition_side_effect(*args, **kwargs):  # noqa: ANN002, ANN003
        nonlocal wait_calls
        wait_calls += 1
        if wait_calls == 1:
            workflow_instance.wake(SessionWorkflowWakeSignal(trigger="manual"))
            return None
        raise TimeoutError

    wait_condition = AsyncMock(side_effect=wait_condition_side_effect)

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

    assert result == "idle_timeout"
    assert wait_condition.await_count == 2
    assert activity_names == [
        CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
        PREPARE_SESSION_EXECUTION_ACTIVITY_NAME,
        INITIALIZE_PI_SESSION_EXECUTION_ACTIVITY_NAME,
        RUN_PI_STEP_ACTIVITY_NAME,
        COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME,
        CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
        CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
        PREPARE_SESSION_EXECUTION_ACTIVITY_NAME,
        INITIALIZE_PI_SESSION_EXECUTION_ACTIVITY_NAME,
        RUN_PI_STEP_ACTIVITY_NAME,
        COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME,
        CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
        CLOSE_PI_SESSION_EXECUTION_ACTIVITY_NAME,
    ]
    assert workflow_instance.get_state().processed_message_count == 2


@pytest.mark.asyncio
async def test_session_workflow_completes_claimed_message_after_prepare_failure() -> (
    None
):
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message("msg_1")
    claim_calls = 0
    completed_results: list[SessionTurnResult] = []

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        nonlocal claim_calls
        if name == CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME:
            claim_calls += 1
            assert kwargs["result_type"] is ClaimedQueuedMessage
            return message if claim_calls == 1 else None
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            raise RuntimeError("missing runtime refs")
        if name in {
            INITIALIZE_PI_SESSION_EXECUTION_ACTIVITY_NAME,
            RUN_PI_STEP_ACTIVITY_NAME,
            RUN_PI_TOOL_CALL_ACTIVITY_NAME,
        }:
            raise AssertionError("Pi runtime activities should not be called")
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            completed_results.append(kwargs["args"][2])
            return message
        raise AssertionError(f"Unexpected activity {name!r}")

    wait_calls = 0

    async def wait_condition_side_effect(*args, **kwargs):  # noqa: ANN002, ANN003
        nonlocal wait_calls
        wait_calls += 1
        if wait_calls == 1:
            workflow_instance.wake(SessionWorkflowWakeSignal(trigger="manual"))
            return None
        raise TimeoutError

    wait_condition = AsyncMock(side_effect=wait_condition_side_effect)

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

    assert result == "idle_timeout"
    assert completed_results == [
        SessionTurnResult(
            status="failed",
            output={"error": {"message": "missing runtime refs"}},
        )
    ]
    assert workflow_instance.get_state().processed_message_count == 1


@pytest.mark.asyncio
async def test_session_workflow_completes_claimed_message_after_initialize_failure() -> (
    None
):
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message("msg_1")
    prepared = _build_prepared(message.message_id)
    claim_calls = 0
    completed_results: list[SessionTurnResult] = []

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        nonlocal claim_calls
        if name == CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME:
            claim_calls += 1
            assert kwargs["result_type"] is ClaimedQueuedMessage
            return message if claim_calls == 1 else None
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            return prepared
        if name == INITIALIZE_PI_SESSION_EXECUTION_ACTIVITY_NAME:
            _assert_initialize_activity_kwargs(kwargs, prepared)
            raise RuntimeError("missing credentials")
        if name in {
            RUN_PI_STEP_ACTIVITY_NAME,
            RUN_PI_TOOL_CALL_ACTIVITY_NAME,
            RUN_PI_LLM_CALL_ACTIVITY_NAME,
        }:
            raise AssertionError("Pi runtime activities should not be called")
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            completed_results.append(kwargs["args"][2])
            return message
        raise AssertionError(f"Unexpected activity {name!r}")

    wait_calls = 0

    async def wait_condition_side_effect(*args, **kwargs):  # noqa: ANN002, ANN003
        nonlocal wait_calls
        wait_calls += 1
        if wait_calls == 1:
            workflow_instance.wake(SessionWorkflowWakeSignal(trigger="manual"))
            return None
        raise TimeoutError

    wait_condition = AsyncMock(side_effect=wait_condition_side_effect)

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

    assert result == "idle_timeout"
    assert completed_results == [
        SessionTurnResult(
            status="failed",
            output={"error": {"message": "missing credentials"}},
        )
    ]
    assert workflow_instance.get_state().processed_message_count == 1


@pytest.mark.asyncio
async def test_session_workflow_shutdown_signal_exits_immediately() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    wait_condition = AsyncMock(side_effect=[workflow_instance.shutdown()])

    with patch.object(workflow_module.workflow, "wait_condition", wait_condition):
        result = await workflow_instance.run(
            SessionWorkflowInput(session_id="sess_123", idle_timeout_seconds=1)
        )

    assert result == "shutdown"


def test_session_workflow_query_exposes_current_state() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    workflow_instance.wake(SessionWorkflowWakeSignal(trigger="manual"))

    assert workflow_instance.get_state() == SessionWorkflowState(
        session_id=None,
        wake_count=1,
        shutdown_requested=False,
        current_message_id=None,
        processed_message_count=0,
    )


@pytest.mark.asyncio
async def test_prepared_session_execution_round_trips_through_temporal_converter() -> (
    None
):
    converter = default_data_converter()
    prepared = _build_prepared("msg_1")

    payloads = await converter.encode([prepared])
    decoded = await converter.decode(payloads, [PreparedSessionExecution])

    assert decoded == [prepared]
