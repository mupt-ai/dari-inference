import pytest

from agent_host.contracts import PiWorkflowSnapshotRef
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
