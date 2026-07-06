from types import SimpleNamespace

import pytest

import agent_host.application.session_execution as session_execution
from agent_host.application.errors import ManifestValidationError, SessionNotFoundError
from agent_host.application.session_execution import (
    SessionExecutionService,
    _build_attachment_workspace_path,
    _extract_llm_config_json,
    _infer_image_content_type,
    _manifest_harness_details,
    _normalize_image_content_type,
)
from agent_host.contracts import (
    DEFAULT_LLM_BASE_URL,
    AgentManifest,
    ManifestHarness,
    RuntimeStateRef,
    SessionTurnEvent,
    SessionTurnResult,
)
from agent_host.db import Message, Session, SessionRuntimeState, Version
from agent_host.domain import MessageStatus
from agent_host.execution import InMemoryObjectStore

from _session_execution_fakes import (
    FakeDbSession as _FakeDbSession,
    FakeMessageService as _FakeMessageService,
    FakeSessionFactory as _FakeSessionFactory,
    file_record as _file_record,
    manifest_with_custom_tools as _manifest_with_custom_tools,
    plain_manifest_json as _plain_manifest_json,
)


def test_extract_llm_config_keeps_prefixed_openai_model_native() -> None:
    config = _extract_llm_config_json({"llm": {"model": "openai/gpt-5.1"}})

    assert config is not None
    assert "base_url" not in config


def test_extract_llm_config_keeps_prefixed_anthropic_model_native() -> None:
    config = _extract_llm_config_json({"llm": {"model": "anthropic/claude-sonnet-4.6"}})

    assert config is not None
    assert "base_url" not in config


def test_extract_llm_config_adds_fireworks_base_url_for_bare_models() -> None:
    config = _extract_llm_config_json({"llm": {"model": "gpt-5.1"}})

    assert config is not None
    assert config["base_url"] == DEFAULT_LLM_BASE_URL


def test_extract_llm_config_adds_fireworks_base_url_for_fireworks_model_slugs() -> None:
    config = _extract_llm_config_json({"llm": {"model": "moonshotai/Kimi-K2.6"}})

    assert config is not None
    assert config["base_url"] == DEFAULT_LLM_BASE_URL


def test_extract_llm_config_uses_router_backend_without_manifest_llm() -> None:
    config = _extract_llm_config_json(
        {"name": "tool-only-agent"},
        runtime_metadata={
            "agent_host": {"model_backend": {"kind": "router", "router_id": "rtr_123"}}
        },
        organization_id="org_123",
        routing_base_url="https://routing.example/",
    )

    assert config == {
        "retry_policy": {
            "maximum_attempts": 3,
            "initial_interval_seconds": 1,
            "backoff_coefficient": 2.0,
            "maximum_interval_seconds": 30,
        },
        "provider": "fireworks",
        "model": "dari/routing",
        "base_url": "https://routing.example/rtr_123",
        "headers": {"X-Dari-Organization-Id": "org_123"},
    }


@pytest.mark.parametrize(
    ("runtime_metadata", "organization_id", "routing_base_url", "message"),
    [
        (
            {"agent_host": {"model_backend": {"kind": "unknown"}}},
            "org_123",
            "https://routing.example",
            "kind must be 'direct' or 'router'",
        ),
        (
            {
                "agent_host": {
                    "model_backend": {"kind": "router", "router_id": "rtr_123"}
                }
            },
            "org_123",
            None,
            "DARI_ROUTING_URL is required",
        ),
        (
            {
                "agent_host": {
                    "model_backend": {"kind": "router", "router_id": "rtr_123"}
                }
            },
            None,
            "https://routing.example",
            "organization_id is required",
        ),
    ],
)
def test_extract_llm_config_rejects_invalid_router_backend_runtime_config(
    runtime_metadata: dict,
    organization_id: str | None,
    routing_base_url: str | None,
    message: str,
) -> None:
    with pytest.raises(ManifestValidationError, match=message):
        _extract_llm_config_json(
            {"llm": {"model": "openai/gpt-5.1"}},
            runtime_metadata=runtime_metadata,
            organization_id=organization_id,
            routing_base_url=routing_base_url,
        )


def test_manifest_harness_details_rejects_missing_or_unknown_harness() -> None:
    with pytest.raises(ManifestValidationError, match="harness block"):
        _manifest_harness_details(AgentManifest())
    with pytest.raises(ManifestValidationError, match="not supported"):
        _manifest_harness_details(
            AgentManifest(
                harness=ManifestHarness(kind="unknown", protocol="runtime/v1")
            )
        )


@pytest.mark.asyncio
async def test_claim_next_queued_message_maps_service_result() -> None:
    message_service = _FakeMessageService()
    service = SessionExecutionService(
        _FakeSessionFactory(object()),  # type: ignore[arg-type]
        message_service=message_service,  # type: ignore[arg-type]
        object_store=InMemoryObjectStore(),
    )

    assert await service.claim_next_queued_message("sess_123") is None

    message_service.next_message = SimpleNamespace(
        session_id="sess_123",
        id="msg_123",
    )
    claimed = await service.claim_next_queued_message("sess_123")
    assert claimed is not None
    assert claimed.session_id == "sess_123"
    assert claimed.message_id == "msg_123"


@pytest.mark.asyncio
async def test_prepare_session_execution_builds_prepared_payload() -> None:
    fake_session = _FakeDbSession(
        {
            (
                Session,
                "sess_123",
            ): SimpleNamespace(
                version_id="ver_123",
                organization_id="org_123",
                created_by_user_id="user_123",
                llm_id=None,
            ),
            (
                Version,
                "ver_123",
            ): SimpleNamespace(
                id="ver_123",
                manifest_json=_plain_manifest_json(),
                runtime_metadata_json={
                    "agent_host": {"execution_backend": "e2b"},
                    "private": {"keep": True},
                },
            ),
            (
                Message,
                "msg_123",
            ): SimpleNamespace(
                id="msg_123",
                session_id="sess_123",
                attempt=3,
                parts=[{"type": "text", "text": "hello"}],
            ),
            (
                SessionRuntimeState,
                "sess_123",
            ): SimpleNamespace(
                harness_kind="flue",
                state_bucket="snapshots",
                state_object_key="sessions/sess_123.tar.gz",
                state_schema_version=1,
                state_json=None,
            ),
        }
    )
    fake_session.execute_result = SimpleNamespace(id="sandbox_123")
    service = SessionExecutionService(
        _FakeSessionFactory(fake_session),  # type: ignore[arg-type]
        message_service=_FakeMessageService(),  # type: ignore[arg-type]
        object_store=InMemoryObjectStore(),
    )

    prepared = await service.prepare_session_execution("sess_123", "msg_123")

    assert prepared.session_id == "sess_123"
    assert prepared.message_id == "msg_123"
    assert prepared.attempt == 3
    assert prepared.version_id == "ver_123"
    assert prepared.message_parts == [{"type": "text", "text": "hello"}]
    assert prepared.session_sandbox_id == "sandbox_123"
    assert prepared.state_ref == RuntimeStateRef(
        bucket="snapshots",
        object_key="sessions/sess_123.tar.gz",
    )
    assert prepared.organization_id == "org_123"
    assert prepared.created_by_user_id == "user_123"
    assert prepared.llm_config_json is not None
    assert prepared.llm_config_json["model"] == "openai/gpt-5.5"
    assert prepared.version_runtime_metadata_json == {
        "agent_host": {"execution_backend": "e2b"},
        "private": {"keep": True},
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("records", "match"),
    [
        ({}, "Unknown session"),
        (
            {
                (
                    Session,
                    "sess_123",
                ): SimpleNamespace(
                    version_id="missing",
                    organization_id="org_123",
                    created_by_user_id="user_123",
                    llm_id=None,
                )
            },
            "pinned to a missing version",
        ),
        (
            {
                (
                    Session,
                    "sess_123",
                ): SimpleNamespace(
                    version_id="ver_123",
                    organization_id="org_123",
                    created_by_user_id="user_123",
                    llm_id=None,
                ),
                (
                    Version,
                    "ver_123",
                ): SimpleNamespace(
                    id="ver_123",
                    manifest_json=_plain_manifest_json(),
                    runtime_metadata_json=None,
                ),
            },
            "Unknown message",
        ),
        (
            {
                (
                    Session,
                    "sess_123",
                ): SimpleNamespace(
                    version_id="ver_123",
                    organization_id="org_123",
                    created_by_user_id="user_123",
                    llm_id=None,
                ),
                (
                    Version,
                    "ver_123",
                ): SimpleNamespace(
                    id="ver_123",
                    manifest_json={"name": ""},
                    runtime_metadata_json=None,
                ),
                (
                    Message,
                    "msg_123",
                ): SimpleNamespace(
                    id="msg_123",
                    session_id="sess_123",
                    attempt=1,
                    parts=[],
                ),
            },
            "Manifest name must be a non-empty string",
        ),
    ],
)
async def test_prepare_session_execution_rejects_missing_state(
    records: dict[tuple[object, str], object | None],
    match: str,
) -> None:
    service = SessionExecutionService(
        _FakeSessionFactory(_FakeDbSession(records)),  # type: ignore[arg-type]
        message_service=_FakeMessageService(),  # type: ignore[arg-type]
        object_store=InMemoryObjectStore(),
    )

    with pytest.raises(
        (ManifestValidationError, RuntimeError, SessionNotFoundError),
        match=match,
    ):
        await service.prepare_session_execution("sess_123", "msg_123")


@pytest.mark.asyncio
async def test_persist_runtime_events_noops_for_empty_and_persists_copies() -> None:
    message_service = _FakeMessageService()
    fake_session = SimpleNamespace(commits=0)

    async def commit() -> None:
        fake_session.commits += 1

    fake_session.commit = commit
    service = SessionExecutionService(
        _FakeSessionFactory(fake_session),  # type: ignore[arg-type]
        message_service=message_service,  # type: ignore[arg-type]
        object_store=InMemoryObjectStore(),
    )

    await service.persist_runtime_events(
        session_id="sess_123",
        message_id="msg_123",
        events=(),
    )
    assert message_service.append_calls == []

    event = SessionTurnEvent(event_type="runtime.progress", data={"step": {"n": 1}})
    await service.persist_runtime_events(
        session_id="sess_123",
        message_id="msg_123",
        events=(event,),
    )
    event.data["step"]["n"] = 2

    assert fake_session.commits == 1
    call = message_service.append_calls[0]
    assert call["commit"] is False
    events = call["events"]
    assert events[0].data == {"step": {"n": 1}}


@pytest.mark.asyncio
async def test_persist_runtime_progress_with_events_and_no_state_ref() -> None:
    session_record = SimpleNamespace(id="sess_123", version_id="ver_123")
    fake_session = _FakeDbSession(
        {
            (Session, "sess_123"): session_record,
            (Version, "ver_123"): SimpleNamespace(manifest_json=_plain_manifest_json()),
        }
    )
    message_service = _FakeMessageService()
    service = SessionExecutionService(
        _FakeSessionFactory(fake_session),  # type: ignore[arg-type]
        message_service=message_service,  # type: ignore[arg-type]
        object_store=InMemoryObjectStore(),
    )
    event = SessionTurnEvent(event_type="runtime.progress", data={"step": {"n": 1}})

    await service.persist_runtime_progress(
        session_id="sess_123",
        message_id="msg_123",
        state_ref=None,
        events=(event,),
    )
    event.data["step"]["n"] = 2

    assert fake_session.commits == 1
    assert message_service.append_calls[0]["events"][0].data == {"step": {"n": 1}}


@pytest.mark.asyncio
async def test_persist_external_tool_request_marks_message_waiting() -> None:
    message = SimpleNamespace(
        id="msg_123",
        session_id="sess_123",
        status=MessageStatus.RUNNING.value,
        attempt=2,
    )
    session_record = SimpleNamespace(
        id="sess_123",
        last_message_id="msg_123",
        last_message_status=MessageStatus.RUNNING.value,
    )
    fake_session = _FakeDbSession(
        {
            (Session, "sess_123"): session_record,
            (Message, "msg_123"): message,
        }
    )
    message_service = _FakeMessageService()
    service = SessionExecutionService(
        _FakeSessionFactory(fake_session),  # type: ignore[arg-type]
        message_service=message_service,  # type: ignore[arg-type]
        object_store=InMemoryObjectStore(),
    )
    event = SessionTurnEvent(event_type="tool.requested", data={"args": {"n": 1}})

    await service.persist_external_tool_request(
        session_id="sess_123",
        message_id="msg_123",
        events=(event,),
    )
    event.data["args"]["n"] = 2

    assert message.status == MessageStatus.WAITING_FOR_TOOL.value
    assert session_record.last_message_status == MessageStatus.WAITING_FOR_TOOL.value
    assert fake_session.flushes == 1
    assert fake_session.commits == 1
    persisted_events = message_service.append_calls[0]["events"]
    assert [event.event_type for event in persisted_events] == [
        "tool.requested",
        "message.status_changed",
    ]
    assert persisted_events[0].data == {"args": {"n": 1}}
    assert persisted_events[1].data["attempt"] == 2


@pytest.mark.asyncio
async def test_persist_external_tool_request_rejects_missing_records() -> None:
    service = SessionExecutionService(
        _FakeSessionFactory(_FakeDbSession({})),  # type: ignore[arg-type]
        message_service=_FakeMessageService(),  # type: ignore[arg-type]
        object_store=InMemoryObjectStore(),
    )

    with pytest.raises(RuntimeError, match="Unknown session"):
        await service.persist_external_tool_request(
            session_id="sess_123",
            message_id="msg_123",
            events=(),
        )

    service = SessionExecutionService(
        _FakeSessionFactory(
            _FakeDbSession({(Session, "sess_123"): SimpleNamespace(id="sess_123")})
        ),  # type: ignore[arg-type]
        message_service=_FakeMessageService(),  # type: ignore[arg-type]
        object_store=InMemoryObjectStore(),
    )
    with pytest.raises(RuntimeError, match="Unknown message"):
        await service.persist_external_tool_request(
            session_id="sess_123",
            message_id="msg_123",
            events=(),
        )


@pytest.mark.asyncio
async def test_persist_runtime_progress_creates_updates_and_rejects_invalid_state() -> (
    None
):
    snapshot = RuntimeStateRef(bucket="snapshots", object_key="next.tar.gz")
    event = SessionTurnEvent(event_type="runtime.snapshot", data={"version": 1})
    message_service = _FakeMessageService()
    fake_session = _FakeDbSession(
        {
            (Session, "sess_123"): SimpleNamespace(id="sess_123", version_id="ver_123"),
            (Version, "ver_123"): SimpleNamespace(
                id="ver_123",
                manifest_json=_plain_manifest_json(),
            ),
        }
    )
    service = SessionExecutionService(
        _FakeSessionFactory(fake_session),  # type: ignore[arg-type]
        message_service=message_service,  # type: ignore[arg-type]
        object_store=InMemoryObjectStore(),
    )

    await service.persist_runtime_progress(
        session_id="sess_123",
        message_id="msg_123",
        state_ref=snapshot,
        events=(event,),
    )
    event.data["version"] = 2

    assert len(fake_session.added) == 1
    assert fake_session.added[0].state_bucket == "snapshots"
    assert fake_session.added[0].state_object_key == "next.tar.gz"
    assert fake_session.commits == 1
    assert message_service.append_calls[0]["events"][0].data == {"version": 1}

    runtime_state = SimpleNamespace(
        harness_kind="flue",
        state_bucket="snapshots",
        state_object_key="next.tar.gz",
        state_schema_version=1,
        state_json=None,
    )
    same_session = _FakeDbSession(
        {
            (Session, "sess_123"): SimpleNamespace(id="sess_123", version_id="ver_123"),
            (Version, "ver_123"): SimpleNamespace(
                id="ver_123",
                manifest_json=_plain_manifest_json(),
            ),
            (SessionRuntimeState, "sess_123"): runtime_state,
        }
    )
    same_message_service = _FakeMessageService()
    service = SessionExecutionService(
        _FakeSessionFactory(same_session),  # type: ignore[arg-type]
        message_service=same_message_service,  # type: ignore[arg-type]
        object_store=InMemoryObjectStore(),
    )
    await service.persist_runtime_progress(
        session_id="sess_123",
        message_id="msg_123",
        state_ref=snapshot,
    )
    assert same_session.commits == 0

    unchanged_event = SessionTurnEvent(event_type="runtime.progress", data={"step": 1})
    await service.persist_runtime_progress(
        session_id="sess_123",
        message_id="msg_123",
        state_ref=snapshot,
        events=(unchanged_event,),
    )
    assert same_session.commits == 1
    assert same_message_service.append_calls[0]["events"][0].data == {"step": 1}

    runtime_state.state_object_key = "old.tar.gz"
    await service.persist_runtime_progress(
        session_id="sess_123",
        message_id="msg_123",
        state_ref=snapshot,
    )
    assert runtime_state.state_object_key == "next.tar.gz"
    assert same_session.commits == 2

    await service.persist_runtime_progress(
        session_id="sess_123",
        message_id="msg_123",
        state_ref=RuntimeStateRef(),
    )
    assert runtime_state.state_bucket is None
    assert runtime_state.state_object_key is None
    assert runtime_state.state_schema_version == 1
    assert runtime_state.state_json is None
    assert same_session.commits == 3

    missing_session_service = SessionExecutionService(
        _FakeSessionFactory(_FakeDbSession({})),  # type: ignore[arg-type]
        message_service=_FakeMessageService(),  # type: ignore[arg-type]
        object_store=InMemoryObjectStore(),
    )
    with pytest.raises(SessionNotFoundError, match="Unknown session"):
        await missing_session_service.persist_runtime_progress(
            session_id="sess_123",
            message_id="msg_123",
            state_ref=snapshot,
        )

    invalid_runtime_service = SessionExecutionService(
        _FakeSessionFactory(
            _FakeDbSession(
                {
                    (Session, "sess_123"): SimpleNamespace(
                        id="sess_123",
                        version_id="ver_123",
                    ),
                    (Version, "ver_123"): SimpleNamespace(
                        id="ver_123",
                        manifest_json=_plain_manifest_json(),
                    ),
                    (
                        SessionRuntimeState,
                        "sess_123",
                    ): SimpleNamespace(harness_kind="other"),
                }
            )
        ),  # type: ignore[arg-type]
        message_service=_FakeMessageService(),  # type: ignore[arg-type]
        object_store=InMemoryObjectStore(),
    )
    with pytest.raises(RuntimeError, match="unsupported runtime"):
        await invalid_runtime_service.persist_runtime_progress(
            session_id="sess_123",
            message_id="msg_123",
            state_ref=snapshot,
        )


@pytest.mark.asyncio
async def test_complete_processed_message_persists_and_rolls_back_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    message_service = _FakeMessageService()
    fake_session = _FakeDbSession({})
    service = SessionExecutionService(
        _FakeSessionFactory(fake_session),  # type: ignore[arg-type]
        message_service=message_service,  # type: ignore[arg-type]
        object_store=InMemoryObjectStore(),
    )
    rollback_calls: list[RuntimeStateRef | None] = []

    async def rollback_snapshot(*, session_id: str, state_ref):
        assert session_id == "sess_123"
        rollback_calls.append(state_ref)

    monkeypatch.setattr(service, "_rollback_runtime_state", rollback_snapshot)
    event = SessionTurnEvent(event_type="runtime.done", data={"nested": {"n": 1}})
    result = SessionTurnResult(
        status="completed",
        output={"text": "done"},
        events=(event,),
    )
    response = await service.complete_processed_message("sess_123", "msg_123", result)
    event.data["nested"]["n"] = 2

    assert response is message_service.complete_response
    processing_result = message_service.complete_calls[0]["result"]
    assert processing_result.status == "completed"
    assert processing_result.output == {"text": "done"}
    assert processing_result.events[0].data == {"nested": {"n": 1}}
    assert rollback_calls == []

    snapshot = RuntimeStateRef(bucket="snapshots", object_key="before.tar.gz")
    await service.complete_processed_message(
        "sess_123",
        "msg_123",
        SessionTurnResult(status="failed", rollback_state_ref=snapshot),
    )
    assert rollback_calls == [snapshot]


@pytest.mark.asyncio
async def test_rollback_runtime_state_branches() -> None:
    snapshot = RuntimeStateRef(bucket="snapshots", object_key="before.tar.gz")
    empty_session = _FakeDbSession({})
    service = SessionExecutionService(
        _FakeSessionFactory(empty_session),  # type: ignore[arg-type]
        message_service=_FakeMessageService(),  # type: ignore[arg-type]
        object_store=InMemoryObjectStore(),
    )
    await service._rollback_runtime_state(
        session_id="sess_123",
        state_ref=None,
    )
    assert empty_session.commits == 0
    empty_session.records[(Session, "sess_123")] = SimpleNamespace(
        id="sess_123",
        version_id="ver_123",
    )
    empty_session.records[(Version, "ver_123")] = SimpleNamespace(
        id="ver_123",
        manifest_json=_plain_manifest_json(),
    )
    await service._rollback_runtime_state(
        session_id="sess_123",
        state_ref=snapshot,
    )
    assert len(empty_session.added) == 1
    assert empty_session.commits == 1

    runtime_state = SimpleNamespace(
        harness_kind="flue",
        state_bucket="snapshots",
        state_object_key="current.tar.gz",
        state_schema_version=1,
        state_json=None,
    )
    state_session = _FakeDbSession({(SessionRuntimeState, "sess_123"): runtime_state})
    service = SessionExecutionService(
        _FakeSessionFactory(state_session),  # type: ignore[arg-type]
        message_service=_FakeMessageService(),  # type: ignore[arg-type]
        object_store=InMemoryObjectStore(),
    )
    await service._rollback_runtime_state(
        session_id="sess_123",
        state_ref=None,
    )
    assert runtime_state.state_bucket is None
    assert runtime_state.state_object_key is None
    assert state_session.commits == 1

    await service._rollback_runtime_state(
        session_id="sess_123",
        state_ref=snapshot,
    )
    assert runtime_state.state_bucket == "snapshots"
    assert runtime_state.state_object_key == "before.tar.gz"
    assert state_session.commits == 2

    assert runtime_state.state_schema_version == 1


@pytest.mark.asyncio
async def test_read_source_bundle_and_payload_builders(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    object_store = InMemoryObjectStore()
    await object_store.write_object(
        bucket="source-bucket",
        object_key="source.tar.gz",
        content_type="application/gzip",
        payload=b"bundle-bytes",
    )
    service = SessionExecutionService(
        _FakeSessionFactory(object()),  # type: ignore[arg-type]
        message_service=_FakeMessageService(),  # type: ignore[arg-type]
        object_store=object_store,
    )
    manifest = _manifest_with_custom_tools()

    class FakeSession:
        async def get(self, model, object_id):
            del model
            assert object_id == "src_123"
            return SimpleNamespace(bucket="source-bucket")

    version = SimpleNamespace(
        id="ver_123",
        source_snapshot_id="src_123",
        source_bundle_key="source.tar.gz",
    )
    assert (
        await service._read_source_bundle_bytes(
            session=FakeSession(),  # type: ignore[arg-type]
            version=version,  # type: ignore[arg-type]
            manifest=manifest,
        )
        == b"bundle-bytes"
    )

    plain_manifest = AgentManifest.from_mapping(
        {
            "name": "support-agent",
            "harness": "flue",
            "instructions": {"system": "prompts/system.md"},
            "llm": {"model": "openai/gpt-5.5"},
            "built_in_tools": [],
            "custom_tools": [],
        }
    )
    assert (
        await service._read_source_bundle_bytes(
            session=FakeSession(),  # type: ignore[arg-type]
            version=version,  # type: ignore[arg-type]
            manifest=plain_manifest,
        )
        is None
    )
    with pytest.raises(RuntimeError, match="pin a source snapshot"):
        await service._read_source_bundle_bytes(
            session=FakeSession(),  # type: ignore[arg-type]
            version=SimpleNamespace(id="ver_123", source_snapshot_id=None),
            manifest=manifest,
        )

    class MissingSnapshotSession:
        async def get(self, model, object_id):
            del model, object_id
            return None

    with pytest.raises(RuntimeError, match="missing source snapshot"):
        await service._read_source_bundle_bytes(
            session=MissingSnapshotSession(),  # type: ignore[arg-type]
            version=version,  # type: ignore[arg-type]
            manifest=manifest,
        )

    monkeypatch.setattr(
        session_execution,
        "build_managed_skills",
        lambda **kwargs: ("skill", kwargs["source_archive_bytes"]),
    )
    assert service._build_managed_skills_payload(
        manifest=manifest,
        source_archive_bytes=b"archive",
    ) == ("skill", b"archive")
    with pytest.raises(RuntimeError, match="Managed skills require"):
        service._build_managed_skills_payload(
            manifest=manifest,
            source_archive_bytes=None,
        )
    assert (
        service._build_managed_skills_payload(
            manifest=plain_manifest,
            source_archive_bytes=None,
        )
        == ()
    )


@pytest.mark.asyncio
async def test_prepare_message_parts_and_attachment_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    object_store = InMemoryObjectStore()
    await object_store.write_object(
        bucket="uploads",
        object_key="files/file_123",
        content_type="application/octet-stream",
        payload=b"\x89PNG\r\n\x1a\nrest",
    )
    service = SessionExecutionService(
        _FakeSessionFactory(object()),  # type: ignore[arg-type]
        message_service=_FakeMessageService(),  # type: ignore[arg-type]
        object_store=object_store,
    )
    file_record = _file_record(content_type="application/octet-stream")

    async def lookup_file_for_principal(session, *, file_id: str, principal_id: str):
        del session, principal_id
        if file_id == "missing":
            return SimpleNamespace(record=None)
        return SimpleNamespace(record=file_record)

    monkeypatch.setattr(
        session_execution,
        "lookup_file_for_principal",
        lookup_file_for_principal,
    )

    prepared = await service._prepare_message_parts(
        object(),  # type: ignore[arg-type]
        parts=[
            {"type": "text", "text": "hello"},
            {"type": "image", "file_id": "file_123"},
        ],
        principal_id="org_123",
    )
    assert prepared[0] == {"type": "text", "text": "hello"}
    assert prepared[1]["bucket"] == "uploads"
    assert (
        prepared[1]["workspace_path"] == ".dari/uploads/file_123/Screen Shot 2026.png"
    )
    assert prepared[1]["content_type"] == "image/png"
    assert prepared[1]["mimeType"] == "image/png"

    with pytest.raises(RuntimeError, match="parts must be objects"):
        await service._prepare_message_parts(
            object(),  # type: ignore[arg-type]
            parts=["bad"],  # type: ignore[list-item]
            principal_id="org_123",
        )
    with pytest.raises(RuntimeError, match="must include file_id"):
        await service._prepare_message_parts(
            object(),  # type: ignore[arg-type]
            parts=[{"type": "file"}],
            principal_id="org_123",
        )
    with pytest.raises(RuntimeError, match="missing or inaccessible"):
        await service._prepare_message_parts(
            object(),  # type: ignore[arg-type]
            parts=[{"type": "file", "file_id": "missing"}],
            principal_id="org_123",
        )

    file_record.bucket = None
    with pytest.raises(RuntimeError, match="missing storage bucket"):
        await service._prepare_message_parts(
            object(),  # type: ignore[arg-type]
            parts=[{"type": "file", "file_id": "file_123"}],
            principal_id="org_123",
        )

    file_record.bucket = "uploads"
    file_record.content_type = "application/octet-stream"
    await object_store.write_object(
        bucket="uploads",
        object_key="files/file_123",
        content_type="application/octet-stream",
        payload=b"not an image",
    )
    with pytest.raises(RuntimeError, match="image attachments require"):
        await service._prepare_message_parts(
            object(),  # type: ignore[arg-type]
            parts=[{"type": "image", "file_id": "file_123"}],
            principal_id="org_123",
        )


def test_attachment_and_image_content_type_helpers() -> None:
    file_record = _file_record(
        file_id="file_123",
        filename="../hello world?.png",
    )
    assert (
        str(_build_attachment_workspace_path(file_record))
        == ".dari/uploads/file_123/hello world?.png"
    )
    assert _normalize_image_content_type(None) is None
    assert _normalize_image_content_type("IMAGE/JPEG; charset=binary") == "image/jpeg"
    assert _normalize_image_content_type("application/octet-stream") is None
    assert _infer_image_content_type(b"\x89PNG\r\n\x1a\nrest") == "image/png"
    assert _infer_image_content_type(b"GIF89arest") == "image/gif"
    assert _infer_image_content_type(b"\xff\xd8\xffrest") == "image/jpeg"
    assert _infer_image_content_type(b"RIFFxxxxWEBPrest") == "image/webp"
    assert _infer_image_content_type(b"plain") is None


def test_extract_llm_config_handles_invalid_and_selectable_configs() -> None:
    assert _extract_llm_config_json("not-a-manifest") is None
    assert _extract_llm_config_json({"llm": {"model": ""}}) is None
    assert (
        _extract_llm_config_json(
            {
                "name": "support-agent",
                "harness": "flue",
                "instructions": {"system": "prompts/system.md"},
                "built_in_tools": [],
                "custom_tools": [],
                "llm": {
                    "default": "fast",
                    "options": {
                        "fast": {
                            "model": "openai/gpt-5.5",
                            "retry_policy": {"maximum_attempts": 4},
                        }
                    },
                },
            },
            "fast",
        )["retry_policy"]["maximum_attempts"]
        == 4
    )
