from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

import agent_host.application.session_execution as session_execution
from agent_host.application.errors import ManifestValidationError, SessionNotFoundError
from agent_host.application.messages import MessageEventSpec
from agent_host.application.session_execution import (
    PI_RUNTIME_KIND,
    SessionExecutionService,
    _build_attachment_workspace_path,
    _extract_llm_config_json,
    _infer_image_content_type,
    _normalize_image_content_type,
)
from agent_host.contracts import (
    DEFAULT_LLM_BASE_URL,
    AgentManifest,
    PiWorkflowSnapshotRef,
    SessionTurnEvent,
    SessionTurnResult,
)
from agent_host.db import File, Message, Session, SessionRuntimeState, Version
from agent_host.domain import MessageStatus
from agent_host.execution import InMemoryObjectStore


def test_extract_llm_config_keeps_prefixed_openai_model_native() -> None:
    config = _extract_llm_config_json({"llm": {"model": "openai/gpt-5.1"}})

    assert config is not None
    assert "base_url" not in config


def test_extract_llm_config_keeps_prefixed_anthropic_model_native() -> None:
    config = _extract_llm_config_json({"llm": {"model": "anthropic/claude-sonnet-4.6"}})

    assert config is not None
    assert "base_url" not in config


def test_extract_llm_config_adds_openrouter_base_url_for_bare_models() -> None:
    config = _extract_llm_config_json({"llm": {"model": "gpt-5.1"}})

    assert config is not None
    assert config["base_url"] == DEFAULT_LLM_BASE_URL


def test_extract_llm_config_adds_openrouter_base_url_for_other_providers() -> None:
    config = _extract_llm_config_json({"llm": {"model": "x-ai/grok-code-fast-1"}})

    assert config is not None
    assert config["base_url"] == DEFAULT_LLM_BASE_URL


def _manifest_with_custom_tools() -> AgentManifest:
    return AgentManifest.from_mapping(
        {
            "name": "support-agent",
            "harness": "pi",
            "instructions": {"system": "prompts/system.md"},
            "llm": {"model": "openai/gpt-5.5"},
            "built_in_tools": [],
            "custom_tools": [
                {
                    "name": "main_tool",
                    "source_name": "main_tool",
                    "source_path": "tools/main_tool",
                    "description": "Run in the sandbox.",
                    "input_schema_json": {"type": "object"},
                    "runtime": "typescript",
                    "handler": "tools/main_tool/tool.ts:handler",
                    "execution_mode": "main",
                },
                {
                    "name": "external_tool",
                    "source_name": "external_tool",
                    "source_path": "tools/external_tool",
                    "description": "Run outside the sandbox.",
                    "input_schema_json": {"type": "object"},
                    "execution_mode": "external",
                },
            ],
            "skills": [
                {
                    "name": "review",
                    "source_path": "skills/review",
                    "skill_file": "skills/review/SKILL.md",
                    "description": "Review code changes.",
                }
            ],
        }
    )


class _FakeSessionContext:
    def __init__(self, session: object) -> None:
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, exc_type, exc, traceback) -> None:
        return None


class _FakeSessionFactory:
    def __init__(self, session: object) -> None:
        self.session = session

    def __call__(self) -> _FakeSessionContext:
        return _FakeSessionContext(self.session)


class _FakeMessageService:
    def __init__(self) -> None:
        self.next_message = None
        self.append_calls: list[dict[str, object]] = []
        self.complete_calls: list[dict[str, object]] = []
        self.complete_response = SimpleNamespace(id="msg_123")

    async def start_next_queued_message(self, session, *, session_id: str):
        del session, session_id
        return self.next_message

    async def append_processing_events(
        self,
        session,
        *,
        session_id: str,
        message_id: str,
        events: tuple[MessageEventSpec, ...],
        commit: bool,
    ) -> None:
        del session
        self.append_calls.append(
            {
                "session_id": session_id,
                "message_id": message_id,
                "events": events,
                "commit": commit,
            }
        )

    async def complete_processed_message(
        self,
        session,
        *,
        session_id: str,
        message_id: str,
        result,
    ):
        del session
        self.complete_calls.append(
            {
                "session_id": session_id,
                "message_id": message_id,
                "result": result,
            }
        )
        return self.complete_response


class _ScalarResult:
    def __init__(self, value: object) -> None:
        self.value = value

    def scalar_one_or_none(self) -> object:
        return self.value


class _FakeDbSession:
    def __init__(self, records: dict[tuple[object, str], object | None]) -> None:
        self.records = records
        self.added: list[object] = []
        self.commits = 0
        self.flushes = 0
        self.execute_result: object | None = None

    async def get(self, model, key: str, **kwargs):
        del kwargs
        return self.records.get((model, key))

    async def execute(self, statement):
        del statement
        return _ScalarResult(self.execute_result)

    def add(self, record: object) -> None:
        self.added.append(record)

    async def flush(self) -> None:
        self.flushes += 1

    async def commit(self) -> None:
        self.commits += 1


def _file_record(
    *,
    file_id: str = "file_123",
    filename: str = "Screen Shot 2026.png",
    content_type: str | None = "image/png",
    bucket: str | None = "uploads",
    storage_key: str = "files/file_123",
) -> File:
    return File(
        id=file_id,
        filename=filename,
        size_bytes=123,
        content_type=content_type,
        bucket=bucket,
        storage_key=storage_key,
        created_by_principal_id="org_123",
        created_at=datetime.now(tz=UTC),
    )


def _plain_manifest_json() -> dict[str, object]:
    return {
        "name": "support-agent",
        "harness": "pi",
        "instructions": {"system": "prompts/system.md"},
        "llm": {"model": "openai/gpt-5.5"},
        "built_in_tools": [],
        "custom_tools": [],
    }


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
                runtime_kind=PI_RUNTIME_KIND,
                snapshot_bucket="snapshots",
                snapshot_object_key="sessions/sess_123.tar.gz",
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
    assert prepared.snapshot_ref == PiWorkflowSnapshotRef(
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
async def test_persist_pi_events_noops_for_empty_and_persists_copies() -> None:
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

    await service.persist_pi_events(
        session_id="sess_123",
        message_id="msg_123",
        events=(),
    )
    assert message_service.append_calls == []

    event = SessionTurnEvent(event_type="pi.progress", data={"step": {"n": 1}})
    await service.persist_pi_events(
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
async def test_persist_pi_progress_creates_updates_and_rejects_invalid_state() -> None:
    snapshot = PiWorkflowSnapshotRef(bucket="snapshots", object_key="next.tar.gz")
    event = SessionTurnEvent(event_type="pi.snapshot", data={"version": 1})
    message_service = _FakeMessageService()
    fake_session = _FakeDbSession({(Session, "sess_123"): SimpleNamespace(id="sess_123")})
    service = SessionExecutionService(
        _FakeSessionFactory(fake_session),  # type: ignore[arg-type]
        message_service=message_service,  # type: ignore[arg-type]
        object_store=InMemoryObjectStore(),
    )

    await service.persist_pi_progress(
        session_id="sess_123",
        message_id="msg_123",
        snapshot_ref=snapshot,
        events=(event,),
    )
    event.data["version"] = 2

    assert len(fake_session.added) == 1
    assert fake_session.added[0].snapshot_bucket == "snapshots"
    assert fake_session.added[0].snapshot_object_key == "next.tar.gz"
    assert fake_session.commits == 1
    assert message_service.append_calls[0]["events"][0].data == {"version": 1}

    runtime_state = SimpleNamespace(
        runtime_kind=PI_RUNTIME_KIND,
        snapshot_bucket="snapshots",
        snapshot_object_key="next.tar.gz",
    )
    same_session = _FakeDbSession(
        {
            (Session, "sess_123"): SimpleNamespace(id="sess_123"),
            (SessionRuntimeState, "sess_123"): runtime_state,
        }
    )
    service = SessionExecutionService(
        _FakeSessionFactory(same_session),  # type: ignore[arg-type]
        message_service=_FakeMessageService(),  # type: ignore[arg-type]
        object_store=InMemoryObjectStore(),
    )
    await service.persist_pi_progress(
        session_id="sess_123",
        message_id="msg_123",
        snapshot_ref=snapshot,
    )
    assert same_session.commits == 0

    runtime_state.snapshot_object_key = "old.tar.gz"
    await service.persist_pi_progress(
        session_id="sess_123",
        message_id="msg_123",
        snapshot_ref=snapshot,
    )
    assert runtime_state.snapshot_object_key == "next.tar.gz"
    assert same_session.commits == 1

    missing_session_service = SessionExecutionService(
        _FakeSessionFactory(_FakeDbSession({})),  # type: ignore[arg-type]
        message_service=_FakeMessageService(),  # type: ignore[arg-type]
        object_store=InMemoryObjectStore(),
    )
    with pytest.raises(SessionNotFoundError, match="Unknown session"):
        await missing_session_service.persist_pi_progress(
            session_id="sess_123",
            message_id="msg_123",
            snapshot_ref=snapshot,
        )

    invalid_runtime_service = SessionExecutionService(
        _FakeSessionFactory(
            _FakeDbSession(
                {
                    (Session, "sess_123"): SimpleNamespace(id="sess_123"),
                    (
                        SessionRuntimeState,
                        "sess_123",
                    ): SimpleNamespace(runtime_kind="other"),
                }
            )
        ),  # type: ignore[arg-type]
        message_service=_FakeMessageService(),  # type: ignore[arg-type]
        object_store=InMemoryObjectStore(),
    )
    with pytest.raises(RuntimeError, match="unsupported runtime"):
        await invalid_runtime_service.persist_pi_progress(
            session_id="sess_123",
            message_id="msg_123",
            snapshot_ref=snapshot,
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
    rollback_calls: list[PiWorkflowSnapshotRef | None] = []

    async def rollback_snapshot(*, session_id: str, snapshot_ref):
        assert session_id == "sess_123"
        rollback_calls.append(snapshot_ref)

    monkeypatch.setattr(service, "_rollback_pi_runtime_snapshot", rollback_snapshot)
    event = SessionTurnEvent(event_type="pi.done", data={"nested": {"n": 1}})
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

    snapshot = PiWorkflowSnapshotRef(bucket="snapshots", object_key="before.tar.gz")
    await service.complete_processed_message(
        "sess_123",
        "msg_123",
        SessionTurnResult(status="failed", rollback_snapshot_ref=snapshot),
    )
    assert rollback_calls == [snapshot]


@pytest.mark.asyncio
async def test_rollback_pi_runtime_snapshot_branches() -> None:
    snapshot = PiWorkflowSnapshotRef(bucket="snapshots", object_key="before.tar.gz")
    empty_session = _FakeDbSession({})
    service = SessionExecutionService(
        _FakeSessionFactory(empty_session),  # type: ignore[arg-type]
        message_service=_FakeMessageService(),  # type: ignore[arg-type]
        object_store=InMemoryObjectStore(),
    )
    await service._rollback_pi_runtime_snapshot(
        session_id="sess_123",
        snapshot_ref=None,
    )
    assert empty_session.commits == 0
    await service._rollback_pi_runtime_snapshot(
        session_id="sess_123",
        snapshot_ref=snapshot,
    )
    assert len(empty_session.added) == 1
    assert empty_session.commits == 1

    runtime_state = SimpleNamespace(
        runtime_kind=PI_RUNTIME_KIND,
        snapshot_bucket="snapshots",
        snapshot_object_key="current.tar.gz",
    )
    state_session = _FakeDbSession(
        {(SessionRuntimeState, "sess_123"): runtime_state}
    )
    service = SessionExecutionService(
        _FakeSessionFactory(state_session),  # type: ignore[arg-type]
        message_service=_FakeMessageService(),  # type: ignore[arg-type]
        object_store=InMemoryObjectStore(),
    )
    await service._rollback_pi_runtime_snapshot(
        session_id="sess_123",
        snapshot_ref=None,
    )
    assert runtime_state.snapshot_bucket is None
    assert runtime_state.snapshot_object_key is None
    assert state_session.commits == 1

    await service._rollback_pi_runtime_snapshot(
        session_id="sess_123",
        snapshot_ref=snapshot,
    )
    assert runtime_state.snapshot_bucket == "snapshots"
    assert runtime_state.snapshot_object_key == "before.tar.gz"
    assert state_session.commits == 2

    runtime_state.runtime_kind = "other"
    await service._rollback_pi_runtime_snapshot(
        session_id="sess_123",
        snapshot_ref=snapshot,
    )
    assert state_session.commits == 2


@pytest.mark.asyncio
async def test_read_source_bundle_and_payload_builders(monkeypatch: pytest.MonkeyPatch) -> None:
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
            "harness": "pi",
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
    monkeypatch.setattr(
        session_execution,
        "build_managed_custom_tools",
        lambda **kwargs: ("main-tool", kwargs["source_archive_bytes"]),
    )
    monkeypatch.setattr(
        session_execution,
        "build_external_custom_tools",
        lambda **kwargs: ("external-tool", kwargs["source_archive_bytes"]),
    )
    assert service._build_managed_skills_payload(
        manifest=manifest,
        source_archive_bytes=b"archive",
    ) == ("skill", b"archive")
    assert service._build_managed_custom_tools_payload(
        manifest=manifest,
        source_archive_bytes=b"archive",
    ) == ("main-tool", b"archive")
    assert service._build_external_custom_tools_payload(
        manifest=manifest,
        source_archive_bytes=b"archive",
    ) == ("external-tool", b"archive")
    with pytest.raises(RuntimeError, match="Managed skills require"):
        service._build_managed_skills_payload(
            manifest=manifest,
            source_archive_bytes=None,
        )
    with pytest.raises(RuntimeError, match="Managed custom tools require"):
        service._build_managed_custom_tools_payload(
            manifest=manifest,
            source_archive_bytes=None,
        )
    with pytest.raises(RuntimeError, match="External custom tools require"):
        service._build_external_custom_tools_payload(
            manifest=manifest,
            source_archive_bytes=None,
        )
    assert service._build_managed_skills_payload(
        manifest=plain_manifest,
        source_archive_bytes=None,
    ) == ()
    assert service._build_managed_custom_tools_payload(
        manifest=plain_manifest,
        source_archive_bytes=None,
    ) == ()
    assert service._build_external_custom_tools_payload(
        manifest=plain_manifest,
        source_archive_bytes=None,
    ) == ()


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
    assert prepared[1]["workspace_path"] == ".dari/uploads/file_123/Screen Shot 2026.png"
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
    assert _extract_llm_config_json(
        {
            "name": "support-agent",
            "harness": "pi",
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
    )["retry_policy"]["maximum_attempts"] == 4
