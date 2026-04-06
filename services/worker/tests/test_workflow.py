from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

import app.workflow as workflow_module
from agent_host.contracts import (
    SessionWorkflowState,
    SessionWorkflowInput,
    SessionWorkflowWakeSignal,
    build_session_workflow_id,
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
async def test_session_workflow_resets_idle_timer_after_wake_signal() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    wait_condition = AsyncMock(
        side_effect=[
            workflow_instance.wake(SessionWorkflowWakeSignal(trigger="manual")),
            TimeoutError,
        ]
    )

    with patch.object(workflow_module.workflow, "wait_condition", wait_condition):
        result = await workflow_instance.run(
            SessionWorkflowInput(session_id="sess_123", idle_timeout_seconds=1)
        )

    assert result == "idle_timeout"
    assert wait_condition.await_count == 2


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
    assert build_session_workflow_id("sess_123") == "session:sess_123"


def test_session_workflow_query_exposes_current_state() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    workflow_instance.wake(SessionWorkflowWakeSignal(trigger="manual"))

    assert workflow_instance.get_state() == SessionWorkflowState(
        session_id=None,
        wake_count=1,
        shutdown_requested=False,
    )
