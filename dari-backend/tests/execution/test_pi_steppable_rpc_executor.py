from __future__ import annotations

from types import SimpleNamespace

import pytest

from agent_host.contracts import (
    PiExternalCustomTool,
    PiSteppableAdvanceRequest,
    PiSteppableState,
    PiWorkflowSnapshotRef,
    PreparedSessionExecution,
)
from agent_host.contracts.helpers.json_payloads import minified_json_dumps, utf8_size
from agent_host.execution.pi import steppable_rpc_executor as module
from agent_host.execution.pi.steppable_rpc_executor import (
    PiSteppableRpcExecutor,
    _normalize_events,
)


class _FakeEnvironmentResolver:
    def __init__(self) -> None:
        self.session_ids: list[str] = []

    async def build_sandbox_environment(self, session_id: str) -> dict[str, str]:
        self.session_ids.append(session_id)
        return {"OPENROUTER_API_KEY": "secret"}


class _FakeSandboxManager:
    def __init__(self) -> None:
        self.calls: list[tuple[PreparedSessionExecution, dict[str, str]]] = []
        self.sandbox = object()

    async def acquire_for_prepared_execution(
        self,
        prepared: PreparedSessionExecution,
        *,
        runtime_environment: dict[str, str],
    ):
        self.calls.append((prepared, runtime_environment))
        return SimpleNamespace(sandbox=self.sandbox)


class _FakeSnapshotStore:
    def __init__(self) -> None:
        self.read_refs: list[PiWorkflowSnapshotRef] = []
        self.written: list[tuple[str, dict]] = []
        self.snapshot_ref = PiWorkflowSnapshotRef(
            bucket="snapshots",
            object_key="after.tar.gz",
        )

    async def read_steppable_snapshot(self, snapshot_ref: PiWorkflowSnapshotRef):
        self.read_refs.append(snapshot_ref)
        return SimpleNamespace(snapshot={"restored": True})

    async def write_steppable_snapshot(self, *, session_id: str, snapshot: dict):
        self.written.append((session_id, snapshot))
        return self.snapshot_ref


class _FakeRuntime:
    def __init__(self) -> None:
        self.installs: list[object] = []
        self.starts: list[tuple[object, dict[str, str], PreparedSessionExecution]] = []
        self.requests: list[tuple[object, dict]] = []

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
        message_parts=[],
        version_runtime_metadata_json=None,
        external_custom_tools=(
            PiExternalCustomTool(
                name="lookup",
                description="Lookup",
                input_schema_json={"type": "object"},
            ),
        ),
    )


def _advance_request(
    *,
    snapshot_ref: PiWorkflowSnapshotRef | None = None,
    input_json: dict | None = None,
) -> PiSteppableAdvanceRequest:
    return PiSteppableAdvanceRequest(
        state=PiSteppableState(
            session_id="sess_123",
            message_id="msg_123",
            attempt=2,
            snapshot_ref=snapshot_ref,
        ),
        input_json={} if input_json is None else input_json,
    )


def _executor(
    *,
    runtime: _FakeRuntime | None = None,
    snapshot_store: _FakeSnapshotStore | None = None,
):
    env = _FakeEnvironmentResolver()
    manager = _FakeSandboxManager()
    store = _FakeSnapshotStore() if snapshot_store is None else snapshot_store
    executor = PiSteppableRpcExecutor(
        session_sandbox_manager=manager,  # type: ignore[arg-type]
        runtime_environment_resolver=env,  # type: ignore[arg-type]
        snapshot_store=store,  # type: ignore[arg-type]
        timeout_seconds=5,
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
    snapshot = PiWorkflowSnapshotRef(bucket="snapshots", object_key="before.tar.gz")
    executor, env, manager, store, runtime = _executor()

    result = await executor.advance(
        prepared=_prepared(),
        request=_advance_request(snapshot_ref=snapshot, input_json={"answer": 42}),
    )

    assert env.session_ids == ["sess_123"]
    assert manager.calls[0][1] == {"OPENROUTER_API_KEY": "secret"}
    assert runtime.installs == [manager.sandbox]
    assert runtime.starts[0][1] == {"OPENROUTER_API_KEY": "secret"}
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
    assert result.state.snapshot_ref == store.snapshot_ref
    assert result.events[0].event_type == "pi.agent_end"
    assert result.events[0].data == {"message": "done"}
    assert result.next_action_json["providerPayloadRef"] == "provider-ref"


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
                        "content": "x" * (module._MAX_EVENT_PAYLOAD_BYTES + 10),
                    }
                ],
            }
        ]
    )

    assert len(events) == 1
    event = events[0]
    assert event.event_type == "pi.agent_end"
    assert event.data["_dariTruncated"] is True
    assert event.data["originalBytes"] > module._MAX_EVENT_PAYLOAD_BYTES
    content = event.data["messages"][0]["content"]
    assert content.startswith("x" * 100)
    assert "Event field truncated by Dari" in content
    assert utf8_size(minified_json_dumps(event.data)) < module._MAX_EVENT_PAYLOAD_BYTES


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
                "items": ["x" * 1280 for _ in range(module._MAX_EVENT_LIST_ITEMS + 3)],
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
    assert event.data["originalBytes"] > module._MAX_EVENT_PAYLOAD_BYTES
    assert "preview" in event.data
    assert utf8_size(minified_json_dumps(event.data)) < module._MAX_EVENT_PAYLOAD_BYTES


def test_normalize_events_includes_metadata_in_size_check() -> None:
    events = _normalize_events(
        [
            {
                "type": "agent_end",
                "metadata": {
                    f"key_{index}": "x" * module._MAX_EVENT_FIELD_BYTES
                    for index in range(8)
                },
            }
        ]
    )

    event = events[0]
    assert event.event_type == "pi.agent_end"
    assert event.data["_dariTruncated"] is True
    assert "preview" in event.data
    assert utf8_size(minified_json_dumps(event.data)) < module._MAX_EVENT_PAYLOAD_BYTES
