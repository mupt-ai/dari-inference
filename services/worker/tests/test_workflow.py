from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

import app.workflow as workflow_module
from agent_host.application import build_session_workflow_id
from agent_host.contracts import (
    ClaimedQueuedMessage,
    PreparedSessionExecution,
    SessionTurnResult,
    SessionWorkflowInput,
    SessionWorkflowState,
    SessionWorkflowWakeSignal,
)
from app.activity_names import (
    CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
    COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME,
    PREPARE_SESSION_EXECUTION_ACTIVITY_NAME,
    RUN_TURN_STUB_ACTIVITY_NAME,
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
        version_id="ver_123",
        manifest_json={"harness": "opencode"},
        runtime_metadata_json={"image": "gcr.io/dari/agent@sha256:123"},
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
async def test_session_workflow_drains_messages_after_wake_signal() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message("msg_1")
    prepared = _build_prepared(message.message_id)
    completed = SessionTurnResult(
        status="failed",
        output={"error": {"message": "Managed session turn runner is not implemented yet."}},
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
            assert args == ()
            assert kwargs["args"] == ["sess_123", message.message_id]
            assert kwargs["result_type"] is PreparedSessionExecution
            return prepared
        if name == RUN_TURN_STUB_ACTIVITY_NAME:
            assert args == (prepared,)
            assert kwargs["result_type"] is SessionTurnResult
            return completed
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            assert args == ()
            assert kwargs["args"] == ["sess_123", message.message_id, completed]
            return message
        raise AssertionError(f"Unexpected activity {name!r}")

    wait_condition = AsyncMock(
        side_effect=[
            workflow_instance.wake(SessionWorkflowWakeSignal(trigger="manual")),
            TimeoutError,
        ]
    )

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
        RUN_TURN_STUB_ACTIVITY_NAME,
        COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME,
        CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
    ]
    assert workflow_instance.get_state() == SessionWorkflowState(
        session_id="sess_123",
        wake_count=1,
        shutdown_requested=False,
        current_message_id=None,
        processed_message_count=1,
    )


@pytest.mark.asyncio
async def test_session_workflow_redrains_when_wake_arrives_during_drain() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    first_message = _build_message("msg_1")
    second_message = _build_message("msg_2")
    first_prepared = _build_prepared(first_message.message_id)
    second_prepared = _build_prepared(second_message.message_id)
    first_result = SessionTurnResult(
        status="failed",
        output={"error": {"message": "first"}},
    )
    second_result = SessionTurnResult(
        status="failed",
        output={"error": {"message": "second"}},
    )
    claim_results = [first_message, None, second_message, None]
    activity_names: list[str] = []
    run_calls = 0

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        nonlocal run_calls
        activity_names.append(name)
        if name == CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME:
            assert kwargs["result_type"] is ClaimedQueuedMessage
            return claim_results.pop(0)
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            assert args == ()
            assert kwargs["args"] in (
                ["sess_123", first_message.message_id],
                ["sess_123", second_message.message_id],
            )
            assert kwargs["result_type"] is PreparedSessionExecution
            return (
                first_prepared
                if kwargs["args"][1] == first_message.message_id
                else second_prepared
            )
        if name == RUN_TURN_STUB_ACTIVITY_NAME:
            run_calls += 1
            assert kwargs["result_type"] is SessionTurnResult
            if run_calls == 1:
                workflow_instance.wake(
                    SessionWorkflowWakeSignal(trigger="message_enqueued")
                )
                return first_result
            return second_result
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            assert args == ()
            assert kwargs["args"][0] == "sess_123"
            return (
                first_message
                if kwargs["args"][1] == first_message.message_id
                else second_message
            )
        raise AssertionError(f"Unexpected activity {name!r}")

    wait_condition = AsyncMock(
        side_effect=[
            workflow_instance.wake(SessionWorkflowWakeSignal(trigger="manual")),
            TimeoutError,
        ]
    )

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
        RUN_TURN_STUB_ACTIVITY_NAME,
        COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME,
        CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
        CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
        PREPARE_SESSION_EXECUTION_ACTIVITY_NAME,
        RUN_TURN_STUB_ACTIVITY_NAME,
        COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME,
        CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
    ]
    assert workflow_instance.get_state().processed_message_count == 2


@pytest.mark.asyncio
async def test_session_workflow_completes_claimed_message_after_prepare_failure() -> None:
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
            assert args == ()
            assert kwargs["args"] == ["sess_123", message.message_id]
            assert kwargs["result_type"] is PreparedSessionExecution
            raise RuntimeError("missing runtime refs")
        if name == RUN_TURN_STUB_ACTIVITY_NAME:
            assert kwargs["result_type"] is SessionTurnResult
            raise AssertionError("run_turn_stub should not be called")
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            assert args == ()
            completed_results.append(kwargs["args"][2])
            return message
        raise AssertionError(f"Unexpected activity {name!r}")

    wait_condition = AsyncMock(
        side_effect=[
            workflow_instance.wake(SessionWorkflowWakeSignal(trigger="manual")),
            TimeoutError,
        ]
    )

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
async def test_session_workflow_shutdown_signal_exits_immediately() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    wait_condition = AsyncMock(side_effect=[workflow_instance.shutdown()])

    with patch.object(workflow_module.workflow, "wait_condition", wait_condition):
        result = await workflow_instance.run(
            SessionWorkflowInput(session_id="sess_123", idle_timeout_seconds=1)
        )

    assert result == "shutdown"


def test_build_session_workflow_id_is_deterministic() -> None:
    assert build_session_workflow_id("sess_123") == "sess_123"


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
