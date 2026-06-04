import pytest

from agent_host.contracts import RuntimeLlmCallRequest, RuntimeStateRef
from agent_host.execution.llm.provider_request_refs import (
    resolve_provider_call_request,
    store_provider_request_by_ref_in_next_action,
)
from agent_host.execution.pi.tool_payload_refs import (
    resolve_tool_input_ref,
    resolve_tool_result_refs,
    store_tool_result_by_ref_for_temporal,
    store_tool_input_by_ref_in_next_action,
)
from agent_host.execution.pi.snapshot_store import (
    ObjectStorePiWorkflowSnapshotStore,
    PiRuntimeSnapshotBundle,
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
async def test_object_store_pi_workflow_snapshot_store_round_trips_json_and_steppable() -> (
    None
):
    object_store = InMemoryObjectStore()
    store = ObjectStorePiWorkflowSnapshotStore(
        object_store=object_store,
        bucket="pi-snapshots",
    )

    ref = await store.write_json(
        session_id="sess_123",
        payload={"schemaVersion": 3, "value": {"ok": True}},
        schema_version=3,
        object_key="session-runtimes/pi/sess_123/snapshots/custom.json",
    )
    assert (await store.read_json(ref))["value"] == {"ok": True}

    steppable_ref = await store.write_steppable_snapshot(
        session_id="sess_123",
        snapshot={"state": "paused"},
    )
    steppable = await store.read_steppable_snapshot(steppable_ref)

    assert steppable == PiRuntimeSnapshotBundle(snapshot={"state": "paused"})


def test_pi_snapshot_bundle_parsers_validate_shapes() -> None:
    assert PiRuntimeSnapshotBundle(snapshot={"ok": True}).to_json_dict() == {
        "schemaVersion": 1,
        "snapshot": {"ok": True},
    }
    with pytest.raises(ValueError, match="JSON object"):
        PiRuntimeSnapshotBundle.from_json_dict([])
    with pytest.raises(ValueError, match="snapshot"):
        PiRuntimeSnapshotBundle.from_json_dict({"snapshot": []})
    with pytest.raises(ValueError, match="schemaVersion"):
        PiRuntimeSnapshotBundle.from_json_dict({"snapshot": {}, "schemaVersion": "1"})

    with pytest.raises(ValueError, match="JSON object"):
        PiWorkflowSnapshotBundle.from_json_dict([])
    with pytest.raises(ValueError, match="environment"):
        PiWorkflowSnapshotBundle.from_json_dict(
            {"environment": [], "sessionLog": {}, "workflowState": {}}
        )
    with pytest.raises(ValueError, match="schemaVersion"):
        PiWorkflowSnapshotBundle.from_json_dict(
            {
                "environment": {},
                "sessionLog": {},
                "workflowState": {},
                "schemaVersion": "1",
            }
        )
    with pytest.raises(ValueError, match="lastTerminalMessages"):
        PiWorkflowSnapshotBundle.from_json_dict(
            {
                "environment": {},
                "sessionLog": {},
                "workflowState": {},
                "lastTerminalMessages": {},
            }
        )


@pytest.mark.asyncio
async def test_snapshot_store_validates_bucket_and_payload_shape() -> None:
    with pytest.raises(ValueError, match="bucket"):
        ObjectStorePiWorkflowSnapshotStore(
            object_store=InMemoryObjectStore(),
            bucket=" ",
        )

    object_store = InMemoryObjectStore()
    store = ObjectStorePiWorkflowSnapshotStore(
        object_store=object_store,
        bucket="pi-snapshots",
    )
    ref = await store.write_json(session_id="sess_123", payload=[])
    with pytest.raises(ValueError, match="JSON object"):
        await store.read_json(ref)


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
        "toolCallId": "tool/123",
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
    ref = stored_by_ref["input"]["_dariRef"]
    assert ref["objectKey"].startswith(
        "session-runtimes/pi/sess_123/tool-inputs/tool_123/"
    )
    assert ref["originalBytes"] > 40_000
    assert "preview" in ref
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
async def test_tool_input_refs_leave_non_tool_and_small_inputs_inline() -> None:
    object_store = InMemoryObjectStore()
    store = ObjectStorePiWorkflowSnapshotStore(
        object_store=object_store,
        bucket="pi-snapshots",
    )

    assert await store_tool_input_by_ref_in_next_action(
        snapshot_store=store,
        session_id="sess_123",
        next_action={"type": "message", "input": {"x": "y"}},
    ) == {"type": "message", "input": {"x": "y"}}

    small_action = {
        "type": "call_tool",
        "toolCallId": "tool_123",
        "tool": "bash",
        "input": {"command": "pwd"},
    }
    assert (
        await store_tool_input_by_ref_in_next_action(
            snapshot_store=store,
            session_id="sess_123",
            next_action=small_action,
        )
        is small_action
    )


@pytest.mark.asyncio
async def test_tool_refs_require_call_id_for_large_inputs() -> None:
    object_store = InMemoryObjectStore()
    store = ObjectStorePiWorkflowSnapshotStore(
        object_store=object_store,
        bucket="pi-snapshots",
    )

    with pytest.raises(RuntimeError, match="tool call id"):
        await store_tool_input_by_ref_in_next_action(
            snapshot_store=store,
            session_id="sess_123",
            next_action={
                "type": "call_tool",
                "tool": "bash",
                "input": {"command": "x" * 40_000},
            },
        )


@pytest.mark.asyncio
async def test_tool_result_refs_round_trip_nested_payloads() -> None:
    object_store = InMemoryObjectStore()
    store = ObjectStorePiWorkflowSnapshotStore(
        object_store=object_store,
        bucket="pi-snapshots",
    )
    result = {"content": [{"text": "x" * 40_000}]}
    string_stored = await store_tool_result_by_ref_for_temporal(
        snapshot_store=store,
        session_id="sess_123",
        tool_call_id=" ",
        result="x" * 40_000,
    )

    stored = await store_tool_result_by_ref_for_temporal(
        snapshot_store=store,
        session_id="sess_123",
        tool_call_id="tool 123",
        result=result,
    )
    resolved = await resolve_tool_result_refs(
        snapshot_store=store,
        payload={"nested": [stored, "inline"]},
    )

    ref = stored["_dariRef"]
    assert ref["objectKey"].startswith(
        "session-runtimes/pi/sess_123/tool-results/tool_123/"
    )
    assert string_stored["_dariRef"]["objectKey"].startswith(
        "session-runtimes/pi/sess_123/tool-results/tool-call/"
    )
    assert string_stored["_dariRef"]["preview"].startswith("x")
    assert "Preview truncated by Dari" in ref["preview"]
    assert resolved == {"nested": [result, "inline"]}


@pytest.mark.asyncio
async def test_tool_result_ref_without_store_keeps_small_result_and_rejects_large() -> (
    None
):
    assert await store_tool_result_by_ref_for_temporal(
        snapshot_store=None,
        session_id="sess_123",
        tool_call_id="tool_123",
        result={"ok": True},
    ) == {"ok": True}

    with pytest.raises(RuntimeError, match="without an object store"):
        await store_tool_result_by_ref_for_temporal(
            snapshot_store=None,
            session_id="sess_123",
            tool_call_id="tool_123",
            result={"content": "x" * 40_000},
        )


@pytest.mark.asyncio
async def test_tool_ref_resolvers_validate_ref_payloads() -> None:
    object_store = InMemoryObjectStore()
    store = ObjectStorePiWorkflowSnapshotStore(
        object_store=object_store,
        bucket="pi-snapshots",
    )

    assert (
        await resolve_tool_input_ref(snapshot_store=store, payload="inline") == "inline"
    )
    assert await resolve_tool_input_ref(
        snapshot_store=store, payload={"value": "inline"}
    ) == {"value": "inline"}

    for payload, message in (
        ({"_dariRef": {"bucket": 123, "objectKey": "ok"}}, "bucket"),
        ({"_dariRef": {"objectKey": "", "schemaVersion": 1}}, "objectKey"),
        ({"_dariRef": {"objectKey": "ok", "schemaVersion": "1"}}, "schemaVersion"),
    ):
        with pytest.raises(RuntimeError, match=message):
            await resolve_tool_input_ref(snapshot_store=store, payload=payload)

    missing_ref = await store.write_json(
        session_id="sess_123",
        payload={"schemaVersion": 1},
    )
    missing_ref_payload = {
        "_dariRef": {
            "bucket": missing_ref.bucket,
            "objectKey": missing_ref.object_key,
            "schemaVersion": missing_ref.schema_version,
        }
    }
    with pytest.raises(RuntimeError, match="missing payload"):
        await resolve_tool_input_ref(snapshot_store=store, payload=missing_ref_payload)
    with pytest.raises(RuntimeError, match="missing payload"):
        await resolve_tool_result_refs(
            snapshot_store=store,
            payload=missing_ref_payload,
        )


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
        request=RuntimeLlmCallRequest(
            kind="provider",
            request_ref=RuntimeStateRef(
                bucket=stored_by_ref_request["bucket"],
                object_key=stored_by_ref_request["object_key"],
                schema_version=stored_by_ref_request["schema_version"],
            ),
        ),
    )

    assert stored_by_ref != next_action
    assert stored_by_ref["callId"] == "call_123"
    assert stored_by_ref_request["stored_by_ref"] is True
    assert stored_by_ref_request["object_key"].startswith(
        "session-runtimes/pi/sess_123/snapshots/"
    )
    assert resolved.model_json == request["model"]
    assert resolved.context_json == request["context"]
    assert resolved.options_json == request["options"]


@pytest.mark.asyncio
async def test_provider_request_refs_leave_small_or_unrelated_actions_inline() -> None:
    object_store = InMemoryObjectStore()
    store = ObjectStorePiWorkflowSnapshotStore(
        object_store=object_store,
        bucket="pi-snapshots",
    )
    small_action = {
        "type": "call_llm",
        "request": {"model": {}, "context": {}, "options": {}},
    }

    assert await store_provider_request_by_ref_in_next_action(
        snapshot_store=store,
        session_id="sess_123",
        next_action={"type": "message"},
    ) == {"type": "message"}
    assert await store_provider_request_by_ref_in_next_action(
        snapshot_store=store,
        session_id="sess_123",
        next_action={"type": "call_llm", "request": "bad"},
    ) == {"type": "call_llm", "request": "bad"}
    assert (
        await store_provider_request_by_ref_in_next_action(
            snapshot_store=store,
            session_id="sess_123",
            next_action=small_action,
        )
        is small_action
    )


@pytest.mark.asyncio
async def test_provider_request_refs_validate_resolution_requirements() -> None:
    object_store = InMemoryObjectStore()
    store = ObjectStorePiWorkflowSnapshotStore(
        object_store=object_store,
        bucket="pi-snapshots",
    )
    request = RuntimeLlmCallRequest(
        kind="provider",
        request_ref=RuntimeStateRef(object_key="missing.json"),
    )

    with pytest.raises(RuntimeError, match="without a snapshot store"):
        await resolve_provider_call_request(snapshot_store=None, request=request)

    ref = await store.write_json(session_id="sess_123", payload={"schemaVersion": 1})
    with pytest.raises(RuntimeError, match="providerRequest"):
        await resolve_provider_call_request(
            snapshot_store=store,
            request=RuntimeLlmCallRequest(
                kind="provider",
                request_ref=ref,
            ),
        )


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

    with pytest.raises(ValueError, match="object_key"):
        store = ObjectStorePiWorkflowSnapshotStore(
            object_store=InMemoryObjectStore(),
            bucket="pi-snapshots",
        )
        # Run through the public read path so object-key validation stays covered.
        import asyncio

        asyncio.run(
            store.read_json(RuntimeStateRef(object_key=" ", bucket="pi-snapshots"))
        )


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

    with pytest.raises(ValueError, match="Invalid Pi workflow snapshot path"):
        await store.read_snapshot(
            RuntimeStateRef(object_key="../bad.json", bucket="pi-snapshots")
        )
