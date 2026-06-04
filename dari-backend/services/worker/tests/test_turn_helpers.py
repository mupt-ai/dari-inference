from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from temporalio.common import RetryPolicy
from temporalio.exceptions import (
    ActivityError,
    ApplicationError,
    CancelledError,
    RetryState,
)

from agent_host.contracts import (
    ExternalToolResultSignal,
    RuntimeCompletedToolCall,
    RuntimeExternalCustomTool,
    RuntimeManagedCustomTool,
    RuntimeAdvanceResult,
    RuntimeTurnPrepared,
    RuntimeAdvanceState,
    SessionTurnEvent,
)
from app.activity_names import RUN_TOOL_CALL_ACTIVITY_NAME
from app.workflow.activities.retry_policies import (
    llm_provider_retry_policy_from_json,
    managed_custom_tool_retry_policy,
    schedule_to_close_timeout_for_retry_policy,
)
import app.workflow.turn.handlers.tools as tool_handlers
import app.workflow.turn.runner as runner_module
from app.workflow.turn.handlers.tools import ExternalToolHandler, ManagedToolHandler
from app.workflow.turn.errors import (
    _activity_timeout_message,
    build_tool_error_result,
    extract_failure_error,
    is_non_retryable_failure,
    tool_activity_failure_message,
)
from app.workflow.turn.runner import RuntimeTurnRunner
from app.workflow.turn.runner import _provider_call_request_from_action_request


def _activity_error(
    *,
    cause: BaseException | None = None,
    retry_state: RetryState = RetryState.IN_PROGRESS,
) -> ActivityError:
    error = ActivityError(
        "Activity task failed",
        scheduled_event_id=1,
        started_event_id=2,
        identity="worker",
        activity_type=RUN_TOOL_CALL_ACTIVITY_NAME,
        activity_id="act_123",
        retry_state=retry_state,
    )
    if cause is not None:
        error.__cause__ = cause
    return error


def test_turn_error_helpers_extract_non_retryable_and_timeout_context() -> None:
    application_error = ApplicationError(
        "tool exploded",
        type="ToolFailure",
        non_retryable=True,
    )
    activity_error = _activity_error(
        cause=application_error,
        retry_state=RetryState.TIMEOUT,
    )

    payload = extract_failure_error(activity_error)

    assert is_non_retryable_failure(activity_error) is True
    assert payload["type"] == "ToolFailure"
    assert payload["message"] == "Tool Call Timed Out"
    assert payload["reason"] == "activity_timeout"
    assert payload["non_retryable"] is True
    assert payload["activity"] == RUN_TOOL_CALL_ACTIVITY_NAME
    assert len(payload["cause_chain"]) == 2


def test_turn_error_helpers_handle_generic_errors_and_fallbacks() -> None:
    assert is_non_retryable_failure(RuntimeError("boom")) is False
    assert build_tool_error_result("x" * 3000)["details"]["error"] == "x" * 2000
    assert tool_activity_failure_message(tool_name="bash", error={}) == (
        "Tool bash failed: Tool activity failed."
    )
    assert _activity_timeout_message(None) == "Activity Timed Out"
    assert _activity_timeout_message("unknown") == "Activity Timed Out"

    payload = extract_failure_error(RuntimeError(""))
    assert payload["type"] == "RuntimeError"
    assert payload["message"] == "RuntimeError"


def test_retry_policy_helpers_cover_defaults_and_backoff_caps() -> None:
    tool = RuntimeManagedCustomTool(
        name="tool",
        description="Tool",
        input_schema_json={"type": "object"},
        runtime="python",
        handler="tools/tool.py:run",
        retries=2,
    )
    retry_policy = managed_custom_tool_retry_policy(tool)
    assert retry_policy.maximum_attempts == 3

    json_policy = llm_provider_retry_policy_from_json(
        {
            "maximum_attempts": 3,
            "initial_interval_seconds": 2,
            "backoff_coefficient": 10,
            "maximum_interval_seconds": 5,
        }
    )
    timeout = schedule_to_close_timeout_for_retry_policy(
        retry_policy=json_policy,
        per_attempt_timeout=timedelta(seconds=10),
        buffer=timedelta(0),
    )
    assert timeout == timedelta(seconds=37)

    assert schedule_to_close_timeout_for_retry_policy(
        retry_policy=RetryPolicy(maximum_attempts=1),
        per_attempt_timeout=timedelta(seconds=10),
        buffer=timedelta(0),
    ) == timedelta(seconds=10)
    assert llm_provider_retry_policy_from_json("bad").maximum_attempts == 3


def test_provider_call_request_from_inline_and_ref_payloads() -> None:
    inline = _provider_call_request_from_action_request(
        {"model": {"id": "m"}, "context": {}, "options": {}}
    )
    assert inline.model_json == {"id": "m"}

    by_ref = _provider_call_request_from_action_request(
        {
            "stored_by_ref": True,
            "bucket": "bucket",
            "object_key": "snapshots/request.json",
            "schema_version": 2,
        }
    )
    assert by_ref.request_ref is not None
    assert by_ref.request_ref.bucket == "bucket"
    assert by_ref.request_ref.schema_version == 2

    with pytest.raises(RuntimeError, match="bucket"):
        _provider_call_request_from_action_request(
            {"stored_by_ref": True, "bucket": 1, "object_key": "ok"}
        )
    with pytest.raises(RuntimeError, match="schema_version"):
        _provider_call_request_from_action_request(
            {"stored_by_ref": True, "schema_version": "1", "object_key": "ok"}
        )
    with pytest.raises(RuntimeError, match="model"):
        _provider_call_request_from_action_request({"context": {}, "options": {}})


class _FakeToolActivities:
    def __init__(
        self,
        *,
        run_result: RuntimeCompletedToolCall | None = None,
        run_error: BaseException | None = None,
        deliver_error: BaseException | None = None,
    ) -> None:
        self.run_result = run_result
        self.run_error = run_error
        self.deliver_error = deliver_error
        self.persisted: list[tuple[str, tuple[SessionTurnEvent, ...]]] = []
        self.external_requests: list[tuple[SessionTurnEvent, ...]] = []
        self.webhook_failures: list[dict[str, object]] = []
        self.run_tool_calls: list[dict[str, object]] = []

    async def persist_runtime_events(
        self,
        *,
        session_id: str,
        message_id: str,
        events: tuple[SessionTurnEvent, ...],
    ) -> None:
        del session_id, message_id
        self.persisted.append((events[0].event_type, events))

    async def persist_external_tool_request(
        self,
        *,
        session_id: str,
        message_id: str,
        events: tuple[SessionTurnEvent, ...],
    ) -> None:
        del session_id, message_id
        self.external_requests.append(events)

    async def deliver_tool_call_webhook(self, **kwargs: object) -> None:
        if self.deliver_error is not None:
            raise self.deliver_error

    async def record_webhook_delivery_failed(self, **kwargs: object) -> None:
        self.webhook_failures.append(kwargs)

    async def run_tool_call(self, **kwargs: object) -> RuntimeCompletedToolCall:
        self.run_tool_calls.append(kwargs)
        if self.run_error is not None:
            raise self.run_error
        assert self.run_result is not None
        return self.run_result


def _prepared(
    *,
    external_tools: tuple[RuntimeExternalCustomTool, ...] = (),
    managed_tools: tuple[RuntimeManagedCustomTool, ...] = (),
) -> RuntimeTurnPrepared:
    return RuntimeTurnPrepared(
        session_id="sess_123",
        message_id="msg_123",
        attempt=2,
        harness_kind="pi",
        harness_protocol="dari-runtime-v1",
        message_parts=[],
        version_runtime_metadata_json=None,
        external_custom_tools=external_tools,
        managed_custom_tools=managed_tools,
    )


@pytest.mark.asyncio
async def test_external_tool_handler_validation_and_missing_tool_paths() -> None:
    activities = _FakeToolActivities()
    handler = ExternalToolHandler(
        activities=activities,  # type: ignore[arg-type]
        shutdown_requested=lambda: False,
        get_external_tool_result=lambda: None,
        set_external_tool_result=lambda value: None,
    )
    prepared = _prepared(
        external_tools=(
            RuntimeExternalCustomTool(
                name="search",
                description="Search",
                input_schema_json={"type": "object", "required": ["query"]},
            ),
        )
    )
    events: list[SessionTurnEvent] = []

    assert (
        await handler.handle(
            session_id="sess_123",
            message_id="msg_123",
            prepared=prepared,
            tool_call_id="call_missing",
            tool_call_id_for_result="call_missing_result",
            tool_name="other",
            args={},
            all_events=events,
        )
        is None
    )
    result = await handler.handle(
        session_id="sess_123",
        message_id="msg_123",
        prepared=prepared,
        tool_call_id="call_1",
        tool_call_id_for_result="call_1_result",
        tool_name="search",
        args={},
        all_events=events,
    )

    assert result is not None
    assert result["is_error"] is True
    assert events[-1].event_type == "tool.call_failed"
    assert activities.persisted[-1][0] == "tool.call_failed"


@pytest.mark.asyncio
async def test_external_tool_handler_timeout_shutdown_and_empty_signal_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def timeout_wait_condition(condition, *, timeout):
        del condition, timeout
        raise TimeoutError

    async def ready_wait_condition(condition, *, timeout):
        del timeout
        assert condition() is False

    async def shutdown_wait_condition(condition, *, timeout):
        del timeout
        assert condition() is True

    monkeypatch.setattr(
        tool_handlers.workflow,
        "now",
        lambda: datetime(2026, 1, 1, tzinfo=UTC),
    )
    monkeypatch.setattr(
        tool_handlers.workflow,
        "wait_condition",
        timeout_wait_condition,
    )
    activities = _FakeToolActivities(deliver_error=_activity_error())
    handler = ExternalToolHandler(
        activities=activities,  # type: ignore[arg-type]
        shutdown_requested=lambda: False,
        get_external_tool_result=lambda: None,
        set_external_tool_result=lambda value: None,
    )
    prepared = _prepared(
        external_tools=(
            RuntimeExternalCustomTool(
                name="search",
                description="Search",
                input_schema_json={"type": "object"},
                timeout_seconds=10,
            ),
        )
    )
    events: list[SessionTurnEvent] = []

    timeout_result = await handler.handle(
        session_id="sess_123",
        message_id="msg_123",
        prepared=prepared,
        tool_call_id="call_timeout",
        tool_call_id_for_result="call_timeout_result",
        tool_name="search",
        args={"query": "docs"},
        all_events=events,
    )

    assert timeout_result is not None
    assert timeout_result["is_error"] is True
    assert activities.webhook_failures[0]["tool_call_id"] == "call_timeout"
    assert events[-1].data["reason"] == "timeout"

    monkeypatch.setattr(
        tool_handlers.workflow,
        "wait_condition",
        ready_wait_condition,
    )
    assert (
        await handler.handle(
            session_id="sess_123",
            message_id="msg_123",
            prepared=prepared,
            tool_call_id="call_none",
            tool_call_id_for_result="call_none_result",
            tool_name="search",
            args={"query": "docs"},
            all_events=events,
        )
        is None
    )

    shutdown_handler = ExternalToolHandler(
        activities=activities,  # type: ignore[arg-type]
        shutdown_requested=lambda: True,
        get_external_tool_result=lambda: ExternalToolResultSignal(
            session_id="sess_123",
            message_id="msg_123",
            tool_call_id="call_shutdown",
            result={"ok": True},
            is_error=False,
        ),
        set_external_tool_result=lambda value: None,
    )
    monkeypatch.setattr(
        tool_handlers.workflow,
        "wait_condition",
        shutdown_wait_condition,
    )
    with pytest.raises(CancelledError):
        await shutdown_handler.handle(
            session_id="sess_123",
            message_id="msg_123",
            prepared=prepared,
            tool_call_id="call_shutdown",
            tool_call_id_for_result="call_shutdown_result",
            tool_name="search",
            args={"query": "docs"},
            all_events=events,
        )


@pytest.mark.asyncio
async def test_managed_tool_handler_success_timeout_and_reraise_paths() -> None:
    prepared = _prepared()
    success_activities = _FakeToolActivities(
        run_result=RuntimeCompletedToolCall(
            tool_call_id="call_1",
            result={"content": [{"type": "text", "text": "ok"}]},
            is_error=False,
        )
    )
    handler = ManagedToolHandler(success_activities)  # type: ignore[arg-type]
    events: list[SessionTurnEvent] = []

    success = await handler.handle(
        session_id="sess_123",
        message_id="msg_123",
        prepared=prepared,
        tool_call_id="call_1",
        tool_call_id_for_result="call_1_result",
        tool_name="bash",
        args={"cmd": "echo ok"},
        all_events=events,
    )

    assert success["is_error"] is False
    assert success_activities.run_tool_calls[0]["request"].tool_name == "bash"

    timeout_activities = _FakeToolActivities(
        run_error=_activity_error(retry_state=RetryState.TIMEOUT)
    )
    timeout_result = await ManagedToolHandler(  # type: ignore[arg-type]
        timeout_activities
    ).handle(
        session_id="sess_123",
        message_id="msg_123",
        prepared=prepared,
        tool_call_id="call_timeout",
        tool_call_id_for_result="call_timeout_result",
        tool_name="bash",
        args={},
        all_events=[],
    )
    assert timeout_result["is_error"] is True
    assert timeout_activities.persisted[-1][0] == "tool.call_failed"

    failing_activities = _FakeToolActivities(run_error=_activity_error())
    with pytest.raises(ActivityError):
        await ManagedToolHandler(failing_activities).handle(  # type: ignore[arg-type]
            session_id="sess_123",
            message_id="msg_123",
            prepared=prepared,
            tool_call_id="call_fail",
            tool_call_id_for_result="call_fail_result",
            tool_name="bash",
            args={},
            all_events=[],
        )


def test_managed_custom_tool_helpers_cover_matches_and_fallback_defaults() -> None:
    tool = RuntimeManagedCustomTool(
        name="main_tool",
        description="Tool",
        input_schema_json={"type": "object"},
        runtime="typescript",
        handler="tools/main.ts:handler",
        timeout_seconds=1,
    )
    prepared = _prepared(managed_tools=(tool,))

    assert tool_handlers.managed_custom_tool_by_name(prepared, "main_tool") is tool
    assert tool_handlers.managed_custom_tool_by_name(prepared, "missing") is None
    assert tool_handlers.managed_custom_tool_attempt_timeout(tool) == timedelta(
        seconds=3
    )

    error = _activity_error(
        cause=ApplicationError(
            "managed failed",
            {"tool_call_id": "call_from_details"},
            type="ManagedCustomToolError",
        )
    )
    completed = tool_handlers._managed_custom_tool_fallback(error, "call_original")
    assert completed is not None
    assert completed.tool_call_id == "call_from_details"
    assert completed.is_error is True


class _FakeTurnActivities:
    def __init__(
        self,
        *,
        prepare_error: BaseException | None = None,
        provider_result: object | None = None,
        provider_results: list[object] | None = None,
        advance_action: dict[str, object] | None = None,
        advance_actions: list[dict[str, object]] | None = None,
        suspend_error: BaseException | None = None,
    ) -> None:
        self.prepare_error = prepare_error
        self.provider_result = provider_result
        self.provider_results = list(provider_results or [])
        self.advance_action = advance_action or {"type": "wait_for_user"}
        self.advance_actions = list(advance_actions or [])
        self.suspend_error = suspend_error
        self.suspend_calls: list[str] = []
        self.provider_costs: list[dict[str, object]] = []
        self.progress_calls: list[dict[str, object]] = []
        self.provision_calls: list[tuple[str, str]] = []
        self.advance_inputs: list[dict[str, object]] = []

    async def prepare_session_execution(self, *, session_id: str, message_id: str):
        del session_id, message_id
        if self.prepare_error is not None:
            raise self.prepare_error
        return _prepared()

    async def provision_session_sandbox(
        self,
        *,
        session_id: str,
        message_id: str,
    ) -> None:
        self.provision_calls.append((session_id, message_id))

    async def runtime_advance(self, request):
        self.advance_inputs.append(request.input_json)
        next_action = (
            self.advance_actions.pop(0) if self.advance_actions else self.advance_action
        )
        return RuntimeAdvanceResult(
            state=RuntimeAdvanceState(
                session_id=request.state.session_id,
                message_id=request.state.message_id,
                attempt=request.state.attempt,
                state_ref=request.state.state_ref,
            ),
            events=(),
            next_action_json=next_action,
        )

    async def persist_runtime_progress(self, **kwargs: object) -> None:
        self.progress_calls.append(kwargs)

    async def run_provider_call(self, **kwargs: object):
        del kwargs
        if self.provider_results:
            return self.provider_results.pop(0)
        return self.provider_result

    async def record_provider_cost(self, **kwargs: object) -> None:
        self.provider_costs.append(kwargs)

    async def suspend_session_sandbox_if_present(self, session_id: str) -> None:
        self.suspend_calls.append(session_id)
        if self.suspend_error is not None:
            raise self.suspend_error


def _runner(
    activities: _FakeTurnActivities,
    *,
    shutdown_requested=lambda: False,
) -> RuntimeTurnRunner:
    return RuntimeTurnRunner(
        activities=activities,  # type: ignore[arg-type]
        shutdown_requested=shutdown_requested,
        get_external_tool_result=lambda: None,
        set_external_tool_result=lambda value: None,
    )


@pytest.mark.asyncio
async def test_runtime_turn_runner_maps_prepare_failure_and_logs_suspend_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    logs: list[str] = []
    monkeypatch.setattr(
        runner_module.workflow,
        "logger",
        SimpleNamespace(exception=lambda message, **kwargs: logs.append(message)),
    )
    activities = _FakeTurnActivities(
        prepare_error=RuntimeError("prepare failed"),
        suspend_error=RuntimeError("suspend failed"),
    )

    result = await _runner(activities).run(
        session_id="sess_123",
        message_id="msg_123",
    )

    assert result.status == "failed"
    assert result.rollback_state_ref is None
    assert activities.suspend_calls == ["sess_123"]
    assert logs == ["session_workflow_turn_failed", "session_sandbox_suspend_failed"]


@pytest.mark.asyncio
async def test_runtime_turn_runner_provider_call_edges() -> None:
    cost = {
        "provider": "openrouter",
        "model": "openai/gpt-5.5",
        "total_cost_usd": "0.01",
    }
    activities = _FakeTurnActivities(
        provider_result=SimpleNamespace(
            message_json={"role": "assistant", "content": []},
            cost_json=cost,
            context_overflow=False,
        )
    )
    runner = _runner(activities)

    result = await runner._run_provider_call(
        session_id="sess_123",
        message_id="msg_123",
        action={"request": {"model": {}, "context": {}, "options": {}}},
        schedule_to_close_timeout=timedelta(seconds=30),
        retry_policy=RetryPolicy(maximum_attempts=1),
        start_to_close_timeout=timedelta(seconds=10),
    )
    with pytest.raises(RuntimeError, match="missing request"):
        await runner._run_provider_call(
            session_id="sess_123",
            message_id="msg_123",
            action={},
            schedule_to_close_timeout=timedelta(seconds=30),
            retry_policy=RetryPolicy(maximum_attempts=1),
            start_to_close_timeout=timedelta(seconds=10),
        )

    activities.provider_result = SimpleNamespace(
        message_json=None,
        cost_json=None,
        context_overflow=False,
    )
    with pytest.raises(RuntimeError, match="no assistant message"):
        await runner._run_provider_call(
            session_id="sess_123",
            message_id="msg_123",
            action={"request": {"model": {}, "context": {}, "options": {}}},
            schedule_to_close_timeout=timedelta(seconds=30),
            retry_policy=RetryPolicy(maximum_attempts=1),
            start_to_close_timeout=timedelta(seconds=10),
        )

    assert result.message_json == {"role": "assistant", "content": []}
    assert activities.provider_costs == [
        {"session_id": "sess_123", "message_id": "msg_123", "cost": cost}
    ]


@pytest.mark.asyncio
async def test_runtime_turn_runner_compacts_once_after_provider_context_overflow() -> (
    None
):
    activities = _FakeTurnActivities(
        provider_results=[
            SimpleNamespace(
                message_json={
                    "role": "assistant",
                    "content": [],
                    "stopReason": "error",
                },
                cost_json=None,
                context_overflow=True,
            ),
            SimpleNamespace(
                message_json={"role": "assistant", "content": []},
                cost_json=None,
                context_overflow=False,
            ),
        ],
        advance_actions=[
            {
                "type": "call_llm",
                "call_id": "llm_1",
                "request": {"model": {}, "context": {}, "options": {}},
            },
            {
                "type": "call_llm",
                "call_id": "llm_2",
                "request": {"model": {}, "context": {}, "options": {}},
            },
            {"type": "wait_for_user"},
        ],
    )

    result = await _runner(activities)._run_prepared(
        session_id="sess_123",
        message_id="msg_123",
        prepared=_prepared(),
    )

    assert result.status == "completed"
    assert activities.advance_inputs[1] == {"type": "compact"}
    assert activities.advance_inputs[2] == {
        "type": "llm_result",
        "call_id": "llm_2",
        "message": {"role": "assistant", "content": []},
    }


@pytest.mark.asyncio
async def test_runtime_turn_runner_prepared_error_unsupported_and_shutdown_paths() -> (
    None
):
    error_result = await _runner(
        _FakeTurnActivities(
            advance_action={"type": "error", "error": {"message": "runtime failed"}}
        )
    )._run_prepared(
        session_id="sess_123",
        message_id="msg_123",
        prepared=_prepared(),
    )
    assert error_result.status == "failed"
    assert error_result.output == {"error": {"message": "runtime failed"}}

    with pytest.raises(RuntimeError, match="Unsupported runtime"):
        await _runner(
            _FakeTurnActivities(advance_action={"type": "mystery"})
        )._run_prepared(
            session_id="sess_123",
            message_id="msg_123",
            prepared=_prepared(),
        )

    with pytest.raises(CancelledError):
        await _runner(
            _FakeTurnActivities(),
            shutdown_requested=lambda: True,
        )._run_prepared(
            session_id="sess_123",
            message_id="msg_123",
            prepared=_prepared(),
        )
