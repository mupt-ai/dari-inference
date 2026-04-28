from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from temporalio.exceptions import ApplicationError, ChildWorkflowError

from app.workflow import session_workflow as workflow_module
from agent_host.contracts import (
    ClaimedQueuedMessage,
    PiLoopWorkflowInput,
    PreparedSessionExecution,
    SessionTurnResult,
    SessionWorkflowInput,
    SessionWorkflowWakeSignal,
)
from app.activity_names import (
    CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
    COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME,
    PREPARE_SESSION_EXECUTION_ACTIVITY_NAME,
    PROVISION_SESSION_SANDBOX_ACTIVITY_NAME,
    SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME,
)


class _ContinueAsNewSentinel(Exception):
    pass


class _FakeChildHandle:
    def __init__(self, result: SessionTurnResult | BaseException) -> None:
        self._result = result
        self.cancelled = False

    def __await__(self):
        return self._await_result().__await__()

    async def _await_result(self) -> SessionTurnResult:
        if isinstance(self._result, BaseException):
            raise self._result
        return self._result

    async def cancel(self) -> None:
        self.cancelled = True


def _build_message(message_id: str = "msg_1") -> ClaimedQueuedMessage:
    return ClaimedQueuedMessage(session_id="sess_123", message_id=message_id)


def _build_prepared(message_id: str = "msg_1") -> PreparedSessionExecution:
    return PreparedSessionExecution(
        session_id="sess_123",
        message_id=message_id,
        attempt=2,
        version_id="ver_123",
        message_parts=[{"type": "text", "text": "Hello"}],
        version_runtime_metadata_json={"agent_host": {"execution_backend": "worker"}},
    )


@pytest.fixture(autouse=True)
def _stub_workflow_patched():
    with patch.object(
        workflow_module.workflow, "patched", MagicMock(return_value=True)
    ):
        yield


@pytest.mark.asyncio
async def test_session_workflow_starts_pi_loop_child_and_completes_message() -> None:
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message()
    prepared = _build_prepared().with_session_sandbox_id("ssbx_123")
    result = SessionTurnResult(status="completed", output={"parts": []})
    claim_results: list[ClaimedQueuedMessage | None] = [message, None]
    completed_results: list[SessionTurnResult] = []
    child_inputs: list[PiLoopWorkflowInput] = []

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        if name == CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME:
            return claim_results.pop(0)
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            return _build_prepared().as_pi_loop_prepared_turn()
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            assert kwargs["args"] == ["sess_123", "msg_1"]
            return None
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            completed_results.append(kwargs["args"][2])
            return message
        if name == SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME:
            return None
        raise AssertionError(f"Unexpected activity {name!r}")

    async def start_child_workflow(name: str, arg: PiLoopWorkflowInput, **kwargs):  # noqa: ANN003
        assert name == workflow_module.PI_LOOP_WORKFLOW_NAME
        assert kwargs["id"] == "pi-loop-sess_123-msg_1-2"
        assert kwargs["task_queue"] == "dari-pi-kernel-test"
        child_inputs.append(arg)
        return _FakeChildHandle(result)

    wait_calls = 0

    async def wait_condition_side_effect(*args, **kwargs):  # noqa: ANN002, ANN003
        nonlocal wait_calls
        wait_calls += 1
        if wait_calls == 1:
            workflow_instance.wake(SessionWorkflowWakeSignal(trigger="manual"))
            return None
        raise TimeoutError

    async def wait_side_effect(tasks, **kwargs):  # noqa: ANN001, ANN003
        await tasks[0]
        return ({tasks[0]}, {tasks[1]})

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
            "start_child_workflow",
            AsyncMock(side_effect=start_child_workflow),
        ),
        patch.object(
            workflow_module.workflow, "wait", AsyncMock(side_effect=wait_side_effect)
        ),
    ):
        run_result = await workflow_instance.run(
            SessionWorkflowInput(
                session_id="sess_123",
                idle_timeout_seconds=1,
                pi_kernel_task_queue="dari-pi-kernel-test",
                activity_task_queue="dari-sessions-test",
            )
        )

    assert run_result == "idle_timeout"
    assert child_inputs == [
        PiLoopWorkflowInput(
            prepared=prepared.as_pi_loop_prepared_turn(),
            activity_task_queue="dari-sessions-test",
        )
    ]
    assert completed_results == [result]


@pytest.mark.asyncio
async def test_session_workflow_records_failed_message_when_pi_loop_child_fails() -> (
    None
):
    workflow_instance = workflow_module.SessionWorkflow()
    message = _build_message()
    claim_results: list[ClaimedQueuedMessage | None] = [message, None]
    completed_results: list[SessionTurnResult] = []
    activity_names: list[str] = []
    child_error = ChildWorkflowError(
        "child failed",
        namespace="default",
        workflow_id="pi-loop-sess_123-msg_1-2",
        run_id="run_123",
        workflow_type=workflow_module.PI_LOOP_WORKFLOW_NAME,
        initiated_event_id=1,
        started_event_id=2,
        retry_state=None,
    )

    async def execute_activity(name: str, *args, **kwargs):  # noqa: ANN002, ANN003
        activity_names.append(name)
        if name == CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME:
            return claim_results.pop(0)
        if name == PREPARE_SESSION_EXECUTION_ACTIVITY_NAME:
            return _build_prepared().as_pi_loop_prepared_turn()
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            return None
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

    async def start_child_workflow(*args, **kwargs):  # noqa: ANN002, ANN003
        return _FakeChildHandle(child_error)

    async def wait_side_effect(tasks, **kwargs):  # noqa: ANN001, ANN003
        try:
            await tasks[0]
        except ChildWorkflowError:
            pass
        return ({tasks[0]}, {tasks[1]})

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
            "start_child_workflow",
            AsyncMock(side_effect=start_child_workflow),
        ),
        patch.object(
            workflow_module.workflow, "wait", AsyncMock(side_effect=wait_side_effect)
        ),
        patch.object(workflow_module.workflow, "logger", MagicMock()),
    ):
        run_result = await workflow_instance.run(
            SessionWorkflowInput(session_id="sess_123", idle_timeout_seconds=1)
        )

    assert run_result == "idle_timeout"
    assert completed_results[0].status == "failed"
    assert completed_results[0].output is not None
    assert completed_results[0].output["error"]["type"] == "ChildWorkflowError"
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
            return _build_prepared().as_pi_loop_prepared_turn()
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            return None
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            return message
        return None

    async def wait_condition_side_effect(*args, **kwargs):  # noqa: ANN002, ANN003
        workflow_instance.wake(SessionWorkflowWakeSignal(trigger="manual"))
        return None

    async def start_child_workflow(*args, **kwargs):  # noqa: ANN002, ANN003
        return _FakeChildHandle(SessionTurnResult(status="completed", output={}))

    async def wait_side_effect(tasks, **kwargs):  # noqa: ANN001, ANN003
        await tasks[0]
        return ({tasks[0]}, {tasks[1]})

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
            "start_child_workflow",
            AsyncMock(side_effect=start_child_workflow),
        ),
        patch.object(
            workflow_module.workflow, "wait", AsyncMock(side_effect=wait_side_effect)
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
                activity_task_queue="dari-sessions-test",
                continue_as_new_after_messages=1,
            )
        )

    assert continue_calls == [
        SessionWorkflowInput(
            session_id="sess_123",
            idle_timeout_seconds=7,
            pi_kernel_task_queue="dari-pi-kernel-test",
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
            return _build_prepared().as_pi_loop_prepared_turn()
        if name == PROVISION_SESSION_SANDBOX_ACTIVITY_NAME:
            return None
        if name == COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME:
            raise ApplicationError("db unreachable", non_retryable=False)
        return None

    async def start_child_workflow(*args, **kwargs):  # noqa: ANN002, ANN003
        return _FakeChildHandle(SessionTurnResult(status="completed", output={}))

    async def wait_side_effect(tasks, **kwargs):  # noqa: ANN001, ANN003
        await tasks[0]
        return ({tasks[0]}, {tasks[1]})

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
        patch.object(
            workflow_module.workflow,
            "start_child_workflow",
            AsyncMock(side_effect=start_child_workflow),
        ),
        patch.object(
            workflow_module.workflow, "wait", AsyncMock(side_effect=wait_side_effect)
        ),
        pytest.raises(ApplicationError, match="db unreachable"),
    ):
        await workflow_instance.run(
            SessionWorkflowInput(session_id="sess_123", idle_timeout_seconds=1)
        )
