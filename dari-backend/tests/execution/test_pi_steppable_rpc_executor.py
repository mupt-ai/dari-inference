from __future__ import annotations

from types import SimpleNamespace

import pytest

from agent_host.contracts import (
    RuntimeExternalCustomTool,
    RuntimeAdvanceRequest,
    RuntimeAdvanceState,
    RuntimeStateRef,
    PreparedSessionExecution,
)
from agent_host.contracts.helpers.json_payloads import minified_json_dumps, utf8_size
from agent_host.contracts.helpers import event_payloads as event_payloads_module
from agent_host.execution.pi import steppable_rpc_executor as module
from agent_host.execution.pi.steppable_rpc_executor import (
    PiRuntimeRpcExecutor,
    _normalize_events,
)
from agent_host.execution.pi.steppable_runtime import PiSandboxRpcStartError


class _FakeEnvironmentResolver:
    def __init__(self) -> None:
        self.session_ids: list[str] = []

    async def build_sandbox_environment(self, session_id: str) -> dict[str, str]:
        self.session_ids.append(session_id)
        return {"BASETEN_API_KEY": "secret"}


class _FakeSandboxManager:
    def __init__(self) -> None:
        self.calls: list[tuple[PreparedSessionExecution, dict[str, str]]] = []
        self.terminated: list[str] = []
        self.sandboxes = [object()]

    @property
    def sandbox(self) -> object:
        return self.sandboxes[0]

    async def acquire_for_prepared_execution(
        self,
        prepared: PreparedSessionExecution,
        *,
        runtime_environment: dict[str, str],
    ):
        self.calls.append((prepared, runtime_environment))
        index = min(len(self.calls) - 1, len(self.sandboxes) - 1)
        return SimpleNamespace(
            sandbox=self.sandboxes[index],
            provisioned=False,
            session_sandbox_id=f"sandbox_{index}",
        )

    async def terminate_session_sandbox(self, session_sandbox_id: str) -> None:
        self.terminated.append(session_sandbox_id)


class _FakeSnapshotStore:
    def __init__(self) -> None:
        self.read_refs: list[RuntimeStateRef] = []
        self.written: list[tuple[str, dict]] = []
        self.state_ref = RuntimeStateRef(
            bucket="snapshots",
            object_key="after.tar.gz",
        )

    async def read_steppable_snapshot(self, state_ref: RuntimeStateRef):
        self.read_refs.append(state_ref)
        return SimpleNamespace(snapshot={"restored": True})

    async def write_steppable_snapshot(self, *, session_id: str, snapshot: dict):
        self.written.append((session_id, snapshot))
        return self.state_ref


class _FakeRuntime:
    def __init__(self) -> None:
        self.installs: list[object] = []
        self.starts: list[tuple[object, dict[str, str], PreparedSessionExecution]] = []
        self.requests: list[tuple[object, dict]] = []
        self.start_errors: list[BaseException] = []

    async def install(self, sandbox: object) -> None:
        self.installs.append(sandbox)

    async def ensure_started(
        self,
        sandbox: object,
        *,
        runtime_environment: dict[str, str],
        prepared: PreparedSessionExecution,
    ) -> None:
        self.starts.append((sandbox, runtime_environment, prepared))
        if self.start_errors:
            raise self.start_errors.pop(0)

    async def request(self, sandbox: object, command: dict):
        self.requests.append((sandbox, command))
        if command["type"] == "restore":
            return {"success": True}
        return {
            "data": {
                "state": {"conversation": ["hello"]},
                "nextAction": {"type": "externalTool", "toolName": "lookup"},
                "events": [
                    {"type": "agent_end", "message": "done"},
                    {"type": 123, "ignored": True},
                ],
            }
        }


def _prepared() -> PreparedSessionExecution:
    return PreparedSessionExecution(
        session_id="sess_123",
        message_id="msg_123",
        attempt=2,
        version_id="ver_123",
        harness_kind="pi",
        harness_protocol="dari-runtime-v1",
        message_parts=[],
        version_runtime_metadata_json=None,
        external_custom_tools=(
            RuntimeExternalCustomTool(
                name="lookup",
                description="Lookup",
                input_schema_json={"type": "object"},
            ),
        ),
    )


def _advance_request(
    *,
    state_ref: RuntimeStateRef | None = None,
    input_json: dict | None = None,
) -> RuntimeAdvanceRequest:
    return RuntimeAdvanceRequest(
        state=RuntimeAdvanceState(
            session_id="sess_123",
            message_id="msg_123",
            attempt=2,
            state_ref=state_ref,
        ),
        input_json={} if input_json is None else input_json,
    )


def _executor(
    *,
    runtime: _FakeRuntime | None = None,
    snapshot_store: _FakeSnapshotStore | None = None,
    pi_ai_import: str | None = None,
):
    env = _FakeEnvironmentResolver()
    manager = _FakeSandboxManager()
    store = _FakeSnapshotStore() if snapshot_store is None else snapshot_store
    executor = PiRuntimeRpcExecutor(
        session_sandbox_manager=manager,  # type: ignore[arg-type]
        runtime_environment_resolver=env,  # type: ignore[arg-type]
        snapshot_store=store,  # type: ignore[arg-type]
        timeout_seconds=5,
        pi_ai_import=pi_ai_import,
    )
    fake_runtime = _FakeRuntime() if runtime is None else runtime
    executor._runtime = fake_runtime  # type: ignore[assignment]
    return executor, env, manager, store, fake_runtime


@pytest.mark.asyncio
async def test_advance_restores_snapshot_and_stores_next_action_refs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stored_tool_actions: list[dict[str, object]] = []
    stored_provider_actions: list[dict[str, object]] = []

    async def store_tool_inputs(**kwargs):
        assert kwargs["external_tool_names"] == frozenset({"lookup"})
        stored_tool_actions.append(kwargs["next_action"])
        return {**kwargs["next_action"], "toolPayloadRef": "tool-ref"}

    async def store_provider_request(**kwargs):
        stored_provider_actions.append(kwargs["next_action"])
        return {**kwargs["next_action"], "providerPayloadRef": "provider-ref"}

    monkeypatch.setattr(
        module,
        "store_tool_input_by_ref_in_next_action",
        store_tool_inputs,
    )
    monkeypatch.setattr(
        module,
        "store_provider_request_by_ref_in_next_action",
        store_provider_request,
    )
    snapshot = RuntimeStateRef(bucket="snapshots", object_key="before.tar.gz")
    executor, env, manager, store, runtime = _executor()

    result = await executor.advance(
        prepared=_prepared(),
        request=_advance_request(state_ref=snapshot, input_json={"answer": 42}),
    )

    assert env.session_ids == ["sess_123"]
    assert manager.calls[0][1] == {"BASETEN_API_KEY": "secret"}
    assert runtime.installs == [manager.sandbox]
    assert runtime.starts[0][1] == {"BASETEN_API_KEY": "secret"}
    assert runtime.requests[0][1] == {"type": "restore", "snapshot": {"restored": True}}
    assert runtime.requests[1][1] == {
        "type": "advance",
        "input": {"answer": 42},
    }
    assert store.read_refs == [snapshot]
    assert store.written == [("sess_123", {"conversation": ["hello"]})]
    assert stored_tool_actions == [{"type": "externalTool", "toolName": "lookup"}]
    assert stored_provider_actions == [
        {
            "type": "externalTool",
            "toolName": "lookup",
            "toolPayloadRef": "tool-ref",
        }
    ]
    assert result.state.state_ref == store.state_ref
    assert result.events[0].event_type == "pi.agent_end"
    assert result.events[0].data == {"message": "done"}
    assert result.next_action_json["providerPayloadRef"] == "provider-ref"


@pytest.mark.asyncio
async def test_advance_passes_pi_ai_import_to_runtime() -> None:
    executor, _, manager, _, runtime = _executor(
        pi_ai_import="/opt/e2e/fixtures/fake-pi-ai"
    )

    await executor.advance(prepared=_prepared(), request=_advance_request())

    assert manager.calls[0][1]["DARI_PI_AI_IMPORT"] == "/opt/e2e/fixtures/fake-pi-ai"
    assert runtime.starts[0][1]["DARI_PI_AI_IMPORT"] == "/opt/e2e/fixtures/fake-pi-ai"


@pytest.mark.asyncio
async def test_advance_translates_manual_compact_command() -> None:
    executor, _, _, _, runtime = _executor()

    await executor.advance(
        prepared=_prepared(),
        request=_advance_request(
            input_json={
                "type": "user_message",
                "message": {
                    "role": "user",
                    "content": [{"type": "text", "text": "/compact keep paths"}],
                },
            }
        ),
    )

    assert runtime.requests[0][1] == {
        "type": "advance",
        "input": {"type": "manual_compact", "instructions": "keep paths"},
    }


@pytest.mark.asyncio
async def test_advance_compacts_oversized_provider_request_before_storing_refs() -> (
    None
):
    runtime = _FakeRuntime()
    runtime_responses = [
        {
            "state": {"before": True},
            "nextAction": {
                "type": "call_llm",
                "callId": "llm_1",
                "request": {
                    "model": {"contextWindow": 1000, "maxTokens": 100},
                    "context": {"messages": [{"content": "x" * 12000}]},
                    "options": {},
                },
            },
            "events": [{"type": "compaction_needed"}],
        },
        {
            "state": {"after": True},
            "nextAction": {
                "type": "call_llm",
                "callId": "llm_2",
                "request": {"model": {}, "context": {}, "options": {}},
            },
            "events": [{"type": "manual_compaction"}],
        },
    ]

    async def sequenced_request(sandbox: object, command: dict):
        runtime.requests.append((sandbox, command))
        return {"data": runtime_responses.pop(0)}

    runtime.request = sequenced_request  # type: ignore[method-assign]
    executor, _, _, store, _ = _executor(runtime=runtime)

    result = await executor.advance(prepared=_prepared(), request=_advance_request())

    assert runtime.requests[0][1]["input"] == {}
    assert runtime.requests[1][1]["input"]["type"] == "manual_compact"
    assert store.written == [("sess_123", {"after": True})]
    assert [event.event_type for event in result.events] == [
        "pi.compaction_needed",
        "pi.manual_compaction",
    ]
    assert result.next_action_json["callId"] == "llm_2"


@pytest.mark.asyncio
async def test_reused_sandbox_start_failure_reacquires_once() -> None:
    runtime = _FakeRuntime()
    runtime.start_errors.append(PiSandboxRpcStartError("stale rpc"))
    executor, _, manager, _, _ = _executor(runtime=runtime)
    manager.sandboxes = [object(), object()]

    await executor.advance(prepared=_prepared(), request=_advance_request())

    assert manager.terminated == ["sandbox_0"]
    assert len(manager.calls) == 2
    assert runtime.installs == manager.sandboxes
    assert [start[0] for start in runtime.starts] == manager.sandboxes


@pytest.mark.asyncio
async def test_advance_rejects_non_object_resolved_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def resolve_tool_results(**kwargs):
        del kwargs
        return ["not", "object"]

    monkeypatch.setattr(module, "resolve_tool_result_refs", resolve_tool_results)
    executor, *_ = _executor()

    with pytest.raises(RuntimeError, match="must resolve to an object"):
        await executor.advance(prepared=_prepared(), request=_advance_request())


def test_normalize_events_truncates_large_pi_event_payloads() -> None:
    events = _normalize_events(
        [
            {
                "type": "agent_end",
                "messages": [
                    {
                        "role": "toolResult",
                        "content": "x"
                        * (event_payloads_module._MAX_EVENT_PAYLOAD_BYTES + 10),
                    }
                ],
            }
        ]
    )

    assert len(events) == 1
    event = events[0]
    assert event.event_type == "pi.agent_end"
    assert event.data["_dariTruncated"] is True
    assert event.data["originalBytes"] > event_payloads_module._MAX_EVENT_PAYLOAD_BYTES
    content = event.data["messages"][0]["content"]
    assert content.startswith("x" * 100)
    assert "Event field truncated by Dari" in content
    assert (
        utf8_size(minified_json_dumps(event.data))
        < event_payloads_module._MAX_EVENT_PAYLOAD_BYTES
    )


def test_normalize_events_ignores_invalid_events_and_preserves_small_payloads() -> None:
    assert _normalize_events({"type": "agent_end"}) == []

    events = _normalize_events(
        [
            {"type": "agent_end", "message": "done", "count": 2},
            {"type": 123, "ignored": True},
            "bad",
        ]
    )

    assert len(events) == 1
    assert events[0].event_type == "pi.agent_end"
    assert events[0].data == {"message": "done", "count": 2}


def test_normalize_events_marks_omitted_list_items() -> None:
    events = _normalize_events(
        [
            {
                "type": "agent_end",
                "items": [
                    "x" * 1280
                    for _ in range(event_payloads_module._MAX_EVENT_LIST_ITEMS + 3)
                ],
            }
        ]
    )

    assert events[0].data["_dariTruncated"] is True
    assert events[0].data["items"][-1] == {
        "_dariTruncated": True,
        "omittedItems": 3,
    }


def test_normalize_events_replaces_still_oversized_event_with_preview() -> None:
    events = _normalize_events(
        [
            {
                "type": "agent_end",
                "metadata": {f"key_{index}": "value" for index in range(20_000)},
            }
        ]
    )

    event = events[0]
    assert event.event_type == "pi.agent_end"
    assert event.data["_dariTruncated"] is True
    assert event.data["originalBytes"] > event_payloads_module._MAX_EVENT_PAYLOAD_BYTES
    assert "preview" in event.data
    assert (
        utf8_size(minified_json_dumps(event.data))
        < event_payloads_module._MAX_EVENT_PAYLOAD_BYTES
    )


def test_normalize_events_includes_metadata_in_size_check() -> None:
    events = _normalize_events(
        [
            {
                "type": "agent_end",
                "metadata": {
                    f"key_{index}": "x" * event_payloads_module._MAX_EVENT_FIELD_BYTES
                    for index in range(8)
                },
            }
        ]
    )

    event = events[0]
    assert event.event_type == "pi.agent_end"
    assert event.data["_dariTruncated"] is True
    assert "preview" in event.data
    assert (
        utf8_size(minified_json_dumps(event.data))
        < event_payloads_module._MAX_EVENT_PAYLOAD_BYTES
    )
