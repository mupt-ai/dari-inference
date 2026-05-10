import pytest

from agent_host.contracts import PiProviderCallRequest, PiWorkflowSnapshotRef
from agent_host.execution.pi.provider_request_refs import (
    resolve_provider_call_request,
    store_provider_request_by_ref_in_next_action,
)
from agent_host.execution.pi.tool_payload_refs import (
    resolve_tool_input_ref,
    store_tool_input_by_ref_in_next_action,
)
from agent_host.execution.pi.snapshot_store import (
    ObjectStorePiWorkflowSnapshotStore,
    PiWorkflowSnapshotBundle,
    build_snapshot_object_key,
    build_tool_input_object_key,
    build_tool_result_object_key,
)
from agent_host.execution.storage.object_store import InMemoryObjectStore


@pytest.mark.asyncio
async def test_object_store_pi_workflow_snapshot_store_round_trips_bundle() -> None:
    object_store = InMemoryObjectStore()
    store = ObjectStorePiWorkflowSnapshotStore(
        object_store=object_store,
        bucket="pi-snapshots",
    )
    bundle = PiWorkflowSnapshotBundle(
        environment={"cwd": "/workspace"},
        session_log={"entries": []},
        workflow_state={"phase": "awaiting_assistant"},
        last_terminal_messages=({"role": "assistant"},),
    )

    ref = await store.write_snapshot(session_id="sess_123", bundle=bundle)
    loaded = await store.read_snapshot(ref)

    assert ref.bucket == "pi-snapshots"
    assert ref.object_key.startswith("session-runtimes/pi/sess_123/snapshots/")
    assert loaded == bundle


@pytest.mark.asyncio
async def test_object_store_pi_workflow_snapshot_store_reads_ref_bucket() -> None:
    object_store = InMemoryObjectStore()
    store = ObjectStorePiWorkflowSnapshotStore(
        object_store=object_store,
        bucket="default-bucket",
    )
    other_store = ObjectStorePiWorkflowSnapshotStore(
        object_store=object_store,
        bucket="other-bucket",
    )
    bundle = PiWorkflowSnapshotBundle(
        environment={},
        session_log={},
        workflow_state={"phase": "completed"},
    )

    ref = await other_store.write_snapshot(session_id="sess_abc", bundle=bundle)
    loaded = await store.read_snapshot(ref)

    assert loaded.workflow_state == {"phase": "completed"}


@pytest.mark.asyncio
async def test_tool_input_refs_round_trip_large_managed_tool_input() -> None:
    object_store = InMemoryObjectStore()
    store = ObjectStorePiWorkflowSnapshotStore(
        object_store=object_store,
        bucket="pi-snapshots",
    )
    next_action = {
        "type": "call_tool",
        "callId": "call_123",
        "toolCallId": "tool_123",
        "tool": "bash",
        "input": {"command": "printf '%s' " + "x" * 40_000},
    }

    stored_by_ref = await store_tool_input_by_ref_in_next_action(
        snapshot_store=store,
        session_id="sess_123",
        next_action=next_action,
    )
    resolved = await resolve_tool_input_ref(
        snapshot_store=store,
        payload=stored_by_ref["input"],
    )

    assert stored_by_ref != next_action
    assert stored_by_ref["input"]["details"]["fullInputObjectKey"].startswith(
        "session-runtimes/pi/sess_123/tool-inputs/tool_123/"
    )
    assert resolved == next_action["input"]


@pytest.mark.asyncio
async def test_tool_input_refs_leave_external_tool_input_inline() -> None:
    object_store = InMemoryObjectStore()
    store = ObjectStorePiWorkflowSnapshotStore(
        object_store=object_store,
        bucket="pi-snapshots",
    )
    next_action = {
        "type": "call_tool",
        "callId": "call_123",
        "toolCallId": "tool_123",
        "tool": "external_search",
        "input": {"query": "x" * 40_000},
    }

    stored_by_ref = await store_tool_input_by_ref_in_next_action(
        snapshot_store=store,
        session_id="sess_123",
        next_action=next_action,
        external_tool_names=frozenset({"external_search"}),
    )

    assert stored_by_ref == next_action


@pytest.mark.asyncio
async def test_provider_request_refs_round_trip_large_next_action() -> None:
    object_store = InMemoryObjectStore()
    store = ObjectStorePiWorkflowSnapshotStore(
        object_store=object_store,
        bucket="pi-snapshots",
    )
    request = {
        "model": {"id": "openai/gpt-5.5"},
        "context": {"messages": [{"role": "tool", "content": "x" * 300_000}]},
        "options": {"temperature": 0},
    }
    next_action = {"type": "call_llm", "callId": "call_123", "request": request}

    stored_by_ref = await store_provider_request_by_ref_in_next_action(
        snapshot_store=store,
        session_id="sess_123",
        next_action=next_action,
    )
    stored_by_ref_request = stored_by_ref["request"]
    resolved = await resolve_provider_call_request(
        snapshot_store=store,
        request=PiProviderCallRequest(
            kind="provider",
            model_json=stored_by_ref_request["model"],
            context_json=stored_by_ref_request["context"],
            options_json=stored_by_ref_request["options"],
        ),
    )

    assert stored_by_ref != next_action
    assert stored_by_ref["callId"] == "call_123"
    assert resolved.model_json == request["model"]
    assert resolved.context_json == request["context"]
    assert resolved.options_json == request["options"]


@pytest.mark.parametrize(
    ("session_id", "snapshot_id", "error"),
    [
        ("", "snap", "session_id"),
        ("sess", "", "snapshot_id"),
    ],
)
def test_build_snapshot_object_key_validates_inputs(
    session_id: str,
    snapshot_id: str,
    error: str,
) -> None:
    with pytest.raises(ValueError, match=error):
        build_snapshot_object_key(session_id, snapshot_id)


def test_build_snapshot_object_key_matches_typescript_shape() -> None:
    assert (
        build_snapshot_object_key("sess_123", "snap_123")
        == "session-runtimes/pi/sess_123/snapshots/snap_123.json"
    )


def test_build_tool_input_object_key_uses_tool_input_prefix() -> None:
    assert (
        build_tool_input_object_key("sess_123", "tool/call", "input_123")
        == "session-runtimes/pi/sess_123/tool-inputs/tool_call/input_123.json"
    )


def test_build_tool_result_object_key_uses_tool_result_prefix() -> None:
    assert (
        build_tool_result_object_key("sess_123", "tool/call", "result_123")
        == "session-runtimes/pi/sess_123/tool-results/tool_call/result_123.json"
    )


@pytest.mark.asyncio
async def test_read_snapshot_rejects_invalid_object_key() -> None:
    object_store = InMemoryObjectStore()
    store = ObjectStorePiWorkflowSnapshotStore(
        object_store=object_store,
        bucket="pi-snapshots",
    )

    with pytest.raises(ValueError, match="Invalid PI workflow snapshot path"):
        await store.read_snapshot(
            PiWorkflowSnapshotRef(object_key="../bad.json", bucket="pi-snapshots")
        )
