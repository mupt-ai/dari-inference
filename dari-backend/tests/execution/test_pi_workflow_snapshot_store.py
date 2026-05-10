import pytest

from agent_host.contracts import PiProviderCallRequest, PiWorkflowSnapshotRef
from agent_host.execution.pi.provider_request_refs import (
    compact_provider_request_in_next_action,
    resolve_provider_call_request,
)
from agent_host.execution.pi.snapshot_store import (
    ObjectStorePiWorkflowSnapshotStore,
    PiWorkflowSnapshotBundle,
    build_snapshot_object_key,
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

    compacted = await compact_provider_request_in_next_action(
        snapshot_store=store,
        session_id="sess_123",
        next_action=next_action,
    )
    compacted_request = compacted["request"]
    resolved = await resolve_provider_call_request(
        snapshot_store=store,
        request=PiProviderCallRequest(
            kind="provider",
            model_json=compacted_request["model"],
            context_json=compacted_request["context"],
            options_json=compacted_request["options"],
        ),
    )

    assert compacted != next_action
    assert compacted["callId"] == "call_123"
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
