from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import io
import tarfile

import pytest
import yaml
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool
from temporalio.exceptions import ApplicationError

from agent_host.application import (
    AgentWebhookService,
    CostEventService,
    MessageService,
    SessionExecutionService,
)
from agent_host.contracts import (
    ClaimedQueuedMessage,
    MessageResponse,
    RuntimeCompletedToolCall,
    RuntimeHostCustomTool,
    RuntimeManagedSkill,
    RuntimeLlmCallRequest,
    RuntimeLlmCallResult,
    RuntimeLlmCost,
    RuntimeAdvanceRequest,
    RuntimeAdvanceResult,
    RuntimeAdvanceState,
    RuntimeToolExecutionContext,
    RuntimeToolCallRequest,
    RuntimeStateRef,
    PreparedSessionExecution,
    SessionTurnEvent,
    SessionTurnResult,
)
from agent_host.db import (
    Agent,
    File,
    Message,
    Organization,
    Session,
    SessionRuntimeState,
    SessionSandbox,
    SessionEvent,
    SourceSnapshot,
    User,
    Version,
    build_async_session_factory,
    metadata,
)
from agent_host.domain import (
    ArchiveFormat,
    ExecutionBackendProvider,
    MessageStatus,
    SessionSandboxStatus,
    SessionStatus,
    SourceSnapshotOrigin,
    SourceSnapshotStatus,
    StorageProvider,
)
from agent_host.execution import (
    CostAttribution,
    InMemoryObjectStore,
    InsecureTestCredentialCipher,
    RuntimeAdapterRegistry,
    SessionSandboxAcquireResult,
)
from agent_host.execution.tools.sandbox_executor import (
    HostCustomToolExecutionError,
)
from app.activities.session import SessionWorkflowActivities
import app.activities.session as session_activities_module


class FakeCostTracker:
    def __init__(self) -> None:
        self.llm_calls: list[dict[str, object]] = []

    async def record_llm_call(self, **kwargs: object) -> str | None:
        self.llm_calls.append(kwargs)
        return "cost_123"

    async def record_e2b_sandbox_runtime(self, **kwargs: object) -> str | None:
        return "cost_e2b_123"

    async def record_modal_sandbox_runtime(self, **kwargs: object) -> str | None:
        return "cost_modal_123"


class FakeWebhookDispatcher:
    async def validate_url(self, webhook_url: str) -> None:
        return None

    async def post_json(self, **kwargs: object) -> None:
        return None


class FakeSandboxToolExecutor:
    def __init__(
        self,
        *,
        execution_error: HostCustomToolExecutionError | None = None,
    ) -> None:
        self.calls: list[
            tuple[
                RuntimeToolExecutionContext | PreparedSessionExecution,
                RuntimeToolCallRequest,
            ]
        ] = []
        self.acquire_calls: list[PreparedSessionExecution] = []
        self.execution_error = execution_error

    async def acquire_session_sandbox(
        self,
        *,
        prepared: PreparedSessionExecution,
    ) -> SessionSandboxAcquireResult:
        self.acquire_calls.append(prepared)
        return SessionSandboxAcquireResult(
            session_sandbox_id="ssbx_123",
            sandbox=object(),
            provisioned=True,
        )

    async def execute_tool_call(
        self,
        *,
        tool_context: RuntimeToolExecutionContext | None = None,
        prepared: PreparedSessionExecution | None = None,
        request: RuntimeToolCallRequest,
        raise_on_host_custom_tool_error: bool = False,
    ):
        self.calls.append(((prepared or tool_context), request))
        if self.execution_error is not None:
            raise self.execution_error
        return RuntimeCompletedToolCall(
            tool_call_id=request.tool_call_id,
            result={"content": [{"type": "text", "text": "hello"}]},
            is_error=False,
        )


class FakeExecutionService:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, object]]] = []
        self.prepared = PreparedSessionExecution(
            session_id="sess_123",
            message_id="msg_1",
            attempt=1,
            version_id="ver_123",
            harness_kind="pi",
            harness_protocol="dari-runtime-v1",
            message_parts=[{"type": "text", "text": "hello"}],
            version_runtime_metadata_json=None,
        )
        self.completed_response = MessageResponse(
            id="msg_1",
            session_id="sess_123",
            sequence_number=1,
            parts=[{"type": "text", "text": "hello"}],
            metadata=None,
            status=MessageStatus.COMPLETED,
            attempt=1,
            output={"parts": []},
            created_at=datetime.now(tz=UTC),
            completed_at=datetime.now(tz=UTC),
        )

    async def claim_next_queued_message(self, *, session_id: str):
        self.calls.append(("claim_next_queued_message", {"session_id": session_id}))
        return ClaimedQueuedMessage(session_id=session_id, message_id="msg_1")

    async def prepare_session_execution(self, *, session_id: str, message_id: str):
        self.calls.append(
            (
                "prepare_session_execution",
                {"session_id": session_id, "message_id": message_id},
            )
        )
        return self.prepared

    async def persist_runtime_progress(self, **kwargs: object) -> None:
        self.calls.append(("persist_runtime_progress", dict(kwargs)))

    async def persist_runtime_events(self, **kwargs: object) -> None:
        self.calls.append(("persist_runtime_events", dict(kwargs)))

    async def persist_external_tool_request(self, **kwargs: object) -> None:
        self.calls.append(("persist_external_tool_request", dict(kwargs)))

    async def complete_processed_message(self, **kwargs: object):
        self.calls.append(("complete_processed_message", dict(kwargs)))
        return self.completed_response


class FakeAgentWebhookService:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, object]]] = []

    async def deliver_tool_call_requested(self, session, **kwargs: object) -> None:
        self.calls.append(
            ("deliver_tool_call_requested", {"session": session, **kwargs})
        )

    async def record_delivery_failed(self, session, **kwargs: object) -> None:
        self.calls.append(("record_delivery_failed", {"session": session, **kwargs}))


class FakeRuntimeAdapter:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    async def advance(self, *, prepared: PreparedSessionExecution, request):
        self.calls.append({"prepared": prepared, "request": request})
        return RuntimeAdvanceResult(
            state=request.state,
            events=(),
            next_action_json={"type": "done"},
        )


class FakeLlmProviderExecutor:
    def __init__(self, *, error: RuntimeError | None = None) -> None:
        self.error = error
        self.calls: list[tuple[RuntimeLlmCallRequest, str]] = []

    async def run_provider_call(
        self, request: RuntimeLlmCallRequest, *, session_id: str
    ):
        self.calls.append((request, session_id))
        if self.error is not None:
            raise self.error
        return RuntimeLlmCallResult(
            kind="assistant_message",
            message_json={"content": [{"type": "text", "text": "hi"}]},
        )


class FakeAsyncActivityHandle:
    def __init__(
        self,
        *,
        fail_raises: Exception | None = None,
        complete_raises: Exception | None = None,
    ) -> None:
        self.fail_raises = fail_raises
        self.complete_raises = complete_raises
        self.completed: list[object] = []
        self.failed: list[Exception] = []

    async def complete(self, result: object) -> None:
        self.completed.append(result)
        if self.complete_raises is not None:
            raise self.complete_raises

    async def fail(self, exc: Exception) -> None:
        self.failed.append(exc)
        if self.fail_raises is not None:
            raise self.fail_raises


class FakeTemporalClient:
    def __init__(self, handle: FakeAsyncActivityHandle) -> None:
        self.handle = handle
        self.tokens: list[bytes] = []

    def get_async_activity_handle(self, *, task_token: bytes):
        self.tokens.append(task_token)
        return self.handle


@dataclass(slots=True)
class FakeSessionSandboxManager:
    suspend_calls: list[str]

    async def suspend_session_sandbox(self, session_sandbox_id: str) -> None:
        self.suspend_calls.append(session_sandbox_id)


@pytest.fixture
async def session_factory() -> async_sessionmaker[AsyncSession]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)

    factory = build_async_session_factory(engine)
    try:
        yield factory
    finally:
        await engine.dispose()


async def _seed_session_context(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    session_status: SessionStatus = SessionStatus.IDLE,
    message_statuses: tuple[MessageStatus, ...] = (MessageStatus.QUEUED,),
    message_parts: tuple[list[dict[str, object]], ...] | None = None,
    session_created_by_user_id: str | None = None,
) -> dict[str, object]:
    async with session_factory() as session:
        user = User(
            id="user_123",
            supabase_user_id="sup_user_123",
            email="user@example.test",
            display_name="User",
        )
        organization = Organization(
            id="org_123",
            name="Test Org",
            slug="test-org",
            created_by_user_id=user.id,
            personal_owner_user_id=None,
        )
        agent = Agent(
            id="agt_123",
            name="support-agent",
            organization_id=organization.id,
            active_version_id=None,
        )
        version = Version(
            id="ver_123",
            agent_id=agent.id,
            source_snapshot_id=None,
            manifest_json={
                "name": "support-agent",
                "harness": "pi",
                "instructions": {"system": "prompts/system.md"},
                "llm": {"model": "openai/gpt-5.5"},
                "built_in_tools": [],
                "custom_tools": [],
                "sandbox": {
                    "provider": "e2b",
                    "provider_api_key_secret": "E2B_API_KEY",
                    "dockerfile": "Dockerfile",
                },
            },
            source_bundle_key="bundles/agent.tar.gz",
            source_metadata=None,
            runtime_metadata_json={"agent_host": {"execution_backend": "worker"}},
            created_by_api_key_id=None,
        )
        session_record = Session(
            id="sess_123",
            organization_id=organization.id,
            agent_id=agent.id,
            version_id=version.id,
            status=session_status.value,
            last_message_id=None,
            last_message_status=None,
            created_by_user_id=session_created_by_user_id,
        )
        agent.active_version_id = version.id
        session.add_all([user, organization, agent, version, session_record])
        await session.flush()

        now = datetime.now(tz=UTC)
        messages: list[Message] = []
        for index, status in enumerate(message_statuses, start=1):
            message = Message(
                id=f"msg_{index}",
                session_id=session_record.id,
                sequence_number=index,
                parts=(
                    [{"type": "text", "text": f"message {index}"}]
                    if message_parts is None
                    else message_parts[index - 1]
                ),
                message_metadata={"message_index": index},
                status=status.value,
                attempt=index,
                output=None,
                created_at=now + timedelta(seconds=index),
                completed_at=None,
            )
            session.add(message)
            messages.append(message)

        await session.flush()
        if messages:
            session_record.last_message_id = messages[-1].id
            session_record.last_message_status = messages[-1].status

        await session.commit()
        return {
            "session_id": session_record.id,
            "version_id": version.id,
            "message_ids": [message.id for message in messages],
        }


def _build_activities(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    cost_tracker: FakeCostTracker | None = None,
    execution_service: object | None = None,
    agent_webhook_service: object | None = None,
    runtime_adapter: object | None = None,
    llm_provider_executor: object | None = None,
    sandbox_tool_executor: FakeSandboxToolExecutor | None = None,
    session_sandbox_manager: FakeSessionSandboxManager | None = None,
    object_store: InMemoryObjectStore | None = None,
    temporal_client: object | None = None,
) -> SessionWorkflowActivities:
    resolved_agent_webhook_service = agent_webhook_service or AgentWebhookService(
        credential_cipher=InsecureTestCredentialCipher(),
        dispatcher=FakeWebhookDispatcher(),
        session_factory=session_factory,
    )
    resolved_execution_service = execution_service or SessionExecutionService(
        session_factory,
        message_service=MessageService(
            CostEventService(),
            lifecycle_webhook_service=resolved_agent_webhook_service,
        ),
        object_store=object_store or InMemoryObjectStore(),
    )
    return SessionWorkflowActivities(
        session_factory=session_factory,
        execution_service=resolved_execution_service,
        agent_webhook_service=resolved_agent_webhook_service,
        source_snapshot_service=object(),
        agent_publishing_service=object(),
        cost_tracker=cost_tracker or FakeCostTracker(),
        sandbox_tool_executor=sandbox_tool_executor or FakeSandboxToolExecutor(),
        runtime_adapter_registry=RuntimeAdapterRegistry(
            {"pi": runtime_adapter} if runtime_adapter is not None else {}
        ),
        llm_provider_executor=llm_provider_executor,
        session_sandbox_manager=(
            session_sandbox_manager or FakeSessionSandboxManager(suspend_calls=[])
        ),
        temporal_client=temporal_client,
    )


def _replace_execution_service(
    activities: SessionWorkflowActivities,
    execution_service: FakeExecutionService,
) -> SessionWorkflowActivities:
    activities._execution_service = execution_service
    return activities


_DEFAULT_SANDBOX = {
    "provider": "e2b",
    "provider_api_key_secret": "E2B_API_KEY",
    "dockerfile": "Dockerfile",
}


def _dump_yaml(payload: dict) -> bytes:
    return yaml.safe_dump(payload, sort_keys=False).encode("utf-8")


def _build_bundle_archive_with_skills() -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(
        fileobj=buffer, mode="w:gz", format=tarfile.PAX_FORMAT
    ) as archive:
        manifest = {
            "name": "support-agent",
            "harness": "pi",
            "instructions": {"system": "prompts/system.md"},
            "llm": {"model": "openai/gpt-5.5"},
            "sandbox": _DEFAULT_SANDBOX,
            "skills": [{"name": "review", "path": "skills/review"}],
        }
        skill_frontmatter = {
            "name": "review",
            "description": "Review code changes.",
        }
        files = {
            "dari.yml": _dump_yaml(manifest),
            "Dockerfile": b"FROM node:20-bookworm\n",
            "prompts/system.md": b"You are a managed worker test bundle.\n",
            "skills/review/SKILL.md": (
                "---\n"
                + yaml.safe_dump(skill_frontmatter, sort_keys=False)
                + "---\n\nReview the current code changes.\n"
            ).encode("utf-8"),
            "skills/review/checklist.md": b"- Inspect changed files\n",
        }
        for relative_path, payload in files.items():
            member = tarfile.TarInfo(relative_path)
            member.size = len(payload)
            member.mode = 0o644
            member.mtime = 0
            archive.addfile(member, io.BytesIO(payload))
    return buffer.getvalue()


def _build_bundle_archive_with_custom_tool() -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(
        fileobj=buffer, mode="w:gz", format=tarfile.PAX_FORMAT
    ) as archive:
        manifest = {
            "name": "support-agent",
            "harness": "pi",
            "instructions": {"system": "prompts/system.md"},
            "llm": {"model": "openai/gpt-5.5"},
            "sandbox": _DEFAULT_SANDBOX,
            "custom_tools": [
                {"name": "repo_search", "path": "tools/repo_search", "kind": "main"}
            ],
        }
        repo_search_tool = {
            "name": "repo_search",
            "description": "Search the repository for matching content.",
            "input_schema": "input.schema.json",
            "runtime": "typescript",
            "handler": "handler.ts:main",
            "retry_policy": {
                "maximum_attempts": 4,
                "initial_interval_seconds": 2,
                "backoff_coefficient": 3.0,
                "maximum_interval_seconds": 10,
            },
            "timeout_seconds": 45,
        }
        local_only_tool = {
            "name": "local_only",
            "description": "Client-side tool that should not be registered.",
            "input_schema": "input.schema.json",
            "runtime": "typescript",
            "handler": "handler.ts:main",
        }
        files = {
            "dari.yml": _dump_yaml(manifest),
            "Dockerfile": b"FROM node:25-bookworm\n",
            "prompts/system.md": b"You are a managed worker test bundle.\n",
            "tools/repo_search/tool.yml": _dump_yaml(repo_search_tool),
            "tools/repo_search/input.schema.json": (
                b'{"type":"object","properties":{"query":{"type":"string"}},"required":["query"]}'
            ),
            "tools/repo_search/handler.ts": (
                b"export async function main(input) { return { matches: [input.query] }; }\n"
            ),
            "tools/local_only/tool.yml": _dump_yaml(local_only_tool),
            "tools/local_only/input.schema.json": (
                b'{"type":"object","properties":{"query":{"type":"string"}}}'
            ),
            "tools/local_only/handler.ts": (
                b"export async function main(input) { return { local: input.query }; }\n"
            ),
        }
        for relative_path, payload in files.items():
            member = tarfile.TarInfo(relative_path)
            member.size = len(payload)
            member.mode = 0o644
            member.mtime = 0
            archive.addfile(member, io.BytesIO(payload))
    return buffer.getvalue()


@pytest.mark.asyncio
async def test_starter_agent_activities_delegate_to_application_helpers(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, dict[str, object]]] = []

    async def publish_helper(session, **kwargs: object):
        calls.append(("publish", {"session": session, **kwargs}))
        return type("Published", (), {"active_version_id": "ver_published"})()

    async def mark_failed_helper(session, **kwargs: object) -> None:
        calls.append(("mark_failed", {"session": session, **kwargs}))

    monkeypatch.setattr(
        session_activities_module,
        "publish_hello_pi_starter_agent",
        publish_helper,
    )
    monkeypatch.setattr(
        session_activities_module,
        "mark_hello_pi_starter_agent_publish_failed",
        mark_failed_helper,
    )
    activities = _build_activities(session_factory)

    assert (
        await activities.publish_starter_agent("agt_123", "org_123", "user_123")
        == "ver_published"
    )
    await activities.mark_starter_agent_publish_failed(
        "agt_123",
        "org_123",
        "bad bundle",
    )

    assert calls[0][0] == "publish"
    assert calls[0][1]["agent_id"] == "agt_123"
    assert calls[0][1]["organization_id"] == "org_123"
    assert calls[0][1]["user_id"] == "user_123"
    assert calls[0][1]["source_snapshot_service"] is activities._source_snapshot_service
    assert calls[0][1]["publishing_service"] is activities._agent_publishing_service
    assert calls[1][0] == "mark_failed"
    assert calls[1][1]["failure_reason"] == "bad bundle"


@pytest.mark.asyncio
async def test_execution_and_webhook_activity_wrappers_forward_arguments(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    execution_service = FakeExecutionService()
    webhook_service = FakeAgentWebhookService()
    activities = _build_activities(
        session_factory,
        execution_service=execution_service,
        agent_webhook_service=webhook_service,
    )
    event = SessionTurnEvent(event_type="runtime.progress", data={"step": 1})
    snapshot = RuntimeStateRef(bucket="snapshots", object_key="snap.tar.gz")

    claimed = await activities.claim_next_queued_message("sess_123")
    await activities.persist_runtime_progress("sess_123", "msg_1", snapshot, (event,))
    await activities.persist_runtime_events("sess_123", "msg_1", (event,))
    await activities.persist_external_tool_request("sess_123", "msg_1", (event,))
    await activities.deliver_tool_call_webhook("sess_123", "msg_1", "tool_123")
    await activities.record_webhook_delivery_failed(
        "sess_123",
        "msg_1",
        "tool_123",
        "delivery timed out",
    )

    assert claimed == ClaimedQueuedMessage(session_id="sess_123", message_id="msg_1")
    assert [name for name, _ in execution_service.calls] == [
        "claim_next_queued_message",
        "persist_runtime_progress",
        "persist_runtime_events",
        "persist_external_tool_request",
    ]
    assert execution_service.calls[1][1] == {
        "session_id": "sess_123",
        "message_id": "msg_1",
        "state_ref": snapshot,
        "events": (event,),
    }
    assert [name for name, _ in webhook_service.calls] == [
        "deliver_tool_call_requested",
        "record_delivery_failed",
    ]
    assert webhook_service.calls[0][1]["tool_call_id"] == "tool_123"
    assert webhook_service.calls[1][1]["error"] == "delivery timed out"


@pytest.mark.asyncio
async def test_runtime_advance_and_provider_activities_handle_config_and_errors(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    request = RuntimeAdvanceRequest(
        state=RuntimeAdvanceState(session_id="sess_123", message_id="msg_1", attempt=1),
        input_json={"type": "start"},
    )
    provider_request = RuntimeLlmCallRequest(
        kind="provider",
        model_json={"id": "openai/gpt-5.5"},
        context_json={"messages": []},
        options_json={},
    )

    missing = _build_activities(
        session_factory,
        execution_service=FakeExecutionService(),
    )
    with pytest.raises(RuntimeError, match="Runtime harness 'pi' is not configured"):
        await missing.runtime_advance(request)
    with pytest.raises(RuntimeError, match="LLM provider executor is not configured"):
        await missing.run_provider_call("sess_123", "msg_1", provider_request)

    execution_service = FakeExecutionService()
    steppable = FakeRuntimeAdapter()
    provider = FakeLlmProviderExecutor()
    configured = _build_activities(
        session_factory,
        execution_service=execution_service,
        runtime_adapter=steppable,
        llm_provider_executor=provider,
    )
    advance_result = await configured.runtime_advance(request)
    provider_result = await configured.run_provider_call(
        "sess_123",
        "msg_1",
        provider_request,
    )

    assert advance_result.next_action_json == {"type": "done"}
    assert steppable.calls[0]["prepared"] is execution_service.prepared
    assert provider_result.kind == "assistant_message"
    assert provider.calls == [(provider_request, "sess_123")]

    non_retryable = _build_activities(
        session_factory,
        execution_service=FakeExecutionService(),
        llm_provider_executor=FakeLlmProviderExecutor(
            error=RuntimeError("status 404 model not found")
        ),
    )
    with pytest.raises(ApplicationError) as exc_info:
        await non_retryable.run_provider_call("sess_123", "msg_1", provider_request)
    assert exc_info.value.non_retryable is True

    retryable = _build_activities(
        session_factory,
        execution_service=FakeExecutionService(),
        llm_provider_executor=FakeLlmProviderExecutor(
            error=RuntimeError("socket reset")
        ),
    )
    with pytest.raises(RuntimeError, match="socket reset"):
        await retryable.run_provider_call("sess_123", "msg_1", provider_request)


@pytest.mark.asyncio
async def test_run_provider_call_sends_activity_heartbeats(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = RuntimeLlmCallRequest(
        kind="provider",
        model_json={"id": "openai/gpt-5.5"},
        context_json={"messages": []},
        options_json={},
    )
    heartbeats: list[tuple[object, ...]] = []

    class SlowLlmProviderExecutor(FakeLlmProviderExecutor):
        async def run_provider_call(
            self, request: RuntimeLlmCallRequest, *, session_id: str
        ) -> RuntimeLlmCallResult:
            await asyncio.sleep(0.03)
            return await super().run_provider_call(request, session_id=session_id)

    monkeypatch.setattr(session_activities_module.activity, "in_activity", lambda: True)
    monkeypatch.setattr(
        session_activities_module.activity,
        "heartbeat",
        lambda *details: heartbeats.append(details),
    )
    monkeypatch.setattr(
        session_activities_module,
        "PROVIDER_ACTIVITY_HEARTBEAT_INTERVAL",
        timedelta(milliseconds=5),
    )

    activities = _build_activities(
        session_factory,
        execution_service=FakeExecutionService(),
        llm_provider_executor=SlowLlmProviderExecutor(),
    )
    result = await activities.run_provider_call("sess_123", "msg_1", request)

    assert result.kind == "assistant_message"
    assert heartbeats
    assert heartbeats[0] == ({"activity": "run_provider_call"},)


@pytest.mark.asyncio
async def test_runtime_advance_activity_heartbeats_while_advancing(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class SlowRuntimeAdapter(FakeRuntimeAdapter):
        async def advance(self, *, prepared: PreparedSessionExecution, request):
            await asyncio.sleep(0.03)
            return await super().advance(prepared=prepared, request=request)

    heartbeats: list[object] = []
    monkeypatch.setattr(
        session_activities_module,
        "_RUNTIME_ADVANCE_HEARTBEAT_INTERVAL_SECONDS",
        0.01,
    )
    monkeypatch.setattr(
        session_activities_module.activity,
        "heartbeat",
        lambda details: heartbeats.append(details),
    )
    request = RuntimeAdvanceRequest(
        state=RuntimeAdvanceState(session_id="sess_123", message_id="msg_1", attempt=1),
        input_json={"type": "start"},
    )
    activities = _build_activities(
        session_factory,
        execution_service=FakeExecutionService(),
        runtime_adapter=SlowRuntimeAdapter(),
    )

    result = await activities.runtime_advance(request)

    assert result.next_action_json == {"type": "done"}
    assert len(heartbeats) >= 2
    assert heartbeats[0] == {
        "phase": "runtime_advance",
        "session_id": "sess_123",
        "message_id": "msg_1",
    }


@pytest.mark.asyncio
async def test_complete_run_tool_call_async_reports_success_and_failures(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = RuntimeToolCallRequest(
        tool_call_id="tool_1",
        tool_name="read",
        raw_arguments={},
        args={},
    )
    result = RuntimeCompletedToolCall(
        tool_call_id="tool_1",
        result={"ok": True},
        is_error=False,
    )
    handle = FakeAsyncActivityHandle()
    activities = _build_activities(
        session_factory,
        temporal_client=FakeTemporalClient(handle),  # type: ignore[arg-type]
    )

    async def execute_success(**kwargs: object):
        assert kwargs["session_id"] == "sess_123"
        return result

    monkeypatch.setattr(activities, "_execute_tool_call", execute_success)
    await activities._complete_run_tool_call_async(
        task_token=b"token",
        session_id="sess_123",
        message_id="msg_1",
        request=request,
    )
    assert handle.completed == [result]
    assert handle.failed == []

    fail_handle = FakeAsyncActivityHandle()
    failing = _build_activities(
        session_factory,
        temporal_client=FakeTemporalClient(fail_handle),  # type: ignore[arg-type]
    )

    async def execute_failure(**kwargs: object):
        del kwargs
        raise RuntimeError("tool exploded")

    monkeypatch.setattr(failing, "_execute_tool_call", execute_failure)
    await failing._complete_run_tool_call_async(
        task_token=b"token",
        session_id="sess_123",
        message_id="msg_1",
        request=request,
    )
    assert str(fail_handle.failed[0]) == "tool exploded"

    report_fail_handle = FakeAsyncActivityHandle(fail_raises=RuntimeError("report bad"))
    report_failing = _build_activities(
        session_factory,
        temporal_client=FakeTemporalClient(report_fail_handle),  # type: ignore[arg-type]
    )
    monkeypatch.setattr(report_failing, "_execute_tool_call", execute_failure)
    await report_failing._complete_run_tool_call_async(
        task_token=b"token",
        session_id="sess_123",
        message_id="msg_1",
        request=request,
    )
    assert str(report_fail_handle.failed[0]) == "tool exploded"

    complete_fail_handle = FakeAsyncActivityHandle(
        complete_raises=RuntimeError("complete bad")
    )
    complete_failing = _build_activities(
        session_factory,
        temporal_client=FakeTemporalClient(complete_fail_handle),  # type: ignore[arg-type]
    )
    monkeypatch.setattr(complete_failing, "_execute_tool_call", execute_success)
    await complete_failing._complete_run_tool_call_async(
        task_token=b"token",
        session_id="sess_123",
        message_id="msg_1",
        request=request,
    )
    assert complete_fail_handle.completed == [result]


@pytest.mark.asyncio
async def test_run_tool_call_temporal_async_path_schedules_background_completion(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeTask:
        def __init__(self) -> None:
            self.callbacks: list[object] = []

        def add_done_callback(self, callback) -> None:
            self.callbacks.append(callback)

    created: list[object] = []
    fake_task = FakeTask()

    def fake_create_task(coro):
        created.append(coro)
        coro.close()
        return fake_task

    monkeypatch.setattr(
        session_activities_module.activity,
        "info",
        lambda: type("Info", (), {"task_token": b"task-token"})(),
    )
    monkeypatch.setattr(
        session_activities_module.activity,
        "raise_complete_async",
        lambda: (_ for _ in ()).throw(RuntimeError("complete async")),
    )
    monkeypatch.setattr(
        session_activities_module.asyncio, "create_task", fake_create_task
    )
    handle = FakeAsyncActivityHandle()
    activities = _build_activities(
        session_factory,
        temporal_client=FakeTemporalClient(handle),  # type: ignore[arg-type]
    )
    request = RuntimeToolCallRequest(
        tool_call_id="tool_1",
        tool_name="read",
        raw_arguments={},
        args={},
    )

    with pytest.raises(RuntimeError, match="complete async"):
        await activities.run_tool_call("sess_123", "msg_1", request)

    assert created
    assert fake_task.callbacks
    assert fake_task in activities._background_tool_tasks


@pytest.mark.asyncio
async def test_prepare_session_execution_includes_snapshot_ref(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seeded = await _seed_session_context(session_factory)
    async with session_factory() as session:
        session.add(
            SessionRuntimeState(
                session_id=seeded["session_id"],
                harness_kind="pi",
                state_bucket="runtime-state-test",
                state_object_key="session-runtimes/pi/sess_123/workflow-snapshot.json",
            )
        )
        await session.commit()

    activities = _build_activities(session_factory)

    prepared = await activities.prepare_session_execution(seeded["session_id"], "msg_1")

    assert prepared.state_ref == RuntimeStateRef(
        bucket="runtime-state-test",
        object_key="session-runtimes/pi/sess_123/workflow-snapshot.json",
    )
    assert prepared.llm_config_json == {
        "model": "openai/gpt-5.5",
    }
    assert prepared.llm_retry_policy_json == {
        "maximum_attempts": 3,
        "initial_interval_seconds": 1,
        "backoff_coefficient": 2.0,
        "maximum_interval_seconds": 30,
    }
    assert prepared.managed_skills == ()


@pytest.mark.asyncio
async def test_prepare_session_execution_includes_llm_config_json(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seeded = await _seed_session_context(session_factory)
    async with session_factory() as session:
        version = await session.get(Version, seeded["version_id"])
        assert version is not None
        version.manifest_json = {
            "name": "support-agent",
            "harness": "pi",
            "instructions": {"system": "prompts/system.md"},
            "llm": {
                "model": "gpt-4.1-mini",
                "base_url": "https://openai-compatible.example/v1",
                "api_key_secret": "COMPAT_API_KEY",
            },
            "built_in_tools": [],
            "custom_tools": [],
            "sandbox": {
                "provider": "e2b",
                "provider_api_key_secret": "E2B_API_KEY",
                "dockerfile": "Dockerfile",
            },
        }
        await session.commit()

    activities = _build_activities(session_factory)

    prepared = await activities.prepare_session_execution(seeded["session_id"], "msg_1")

    assert prepared.llm_config_json == {
        "model": "gpt-4.1-mini",
        "base_url": "https://openai-compatible.example/v1",
    }
    assert prepared.llm_retry_policy_json == {
        "maximum_attempts": 3,
        "initial_interval_seconds": 1,
        "backoff_coefficient": 2.0,
        "maximum_interval_seconds": 30,
    }


@pytest.mark.asyncio
async def test_prepare_session_execution_keeps_native_provider_for_byok_openai(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seeded = await _seed_session_context(session_factory)
    async with session_factory() as session:
        version = await session.get(Version, seeded["version_id"])
        assert version is not None
        version.manifest_json = {
            "name": "support-agent",
            "harness": "pi",
            "instructions": {"system": "prompts/system.md"},
            "llm": {
                "model": "openai/gpt-4.1-mini",
                "api_key_secret": "MY_OPENAI_KEY",
            },
            "built_in_tools": [],
            "custom_tools": [],
            "sandbox": {
                "provider": "e2b",
                "provider_api_key_secret": "E2B_API_KEY",
                "dockerfile": "Dockerfile",
            },
        }
        await session.commit()

    activities = _build_activities(session_factory)

    prepared = await activities.prepare_session_execution(seeded["session_id"], "msg_1")

    assert prepared.llm_config_json == {"model": "openai/gpt-4.1-mini"}


@pytest.mark.asyncio
async def test_prepare_session_execution_overrides_llm_for_router_backend(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seeded = await _seed_session_context(session_factory)
    async with session_factory() as session:
        version = await session.get(Version, seeded["version_id"])
        assert version is not None
        version.runtime_metadata_json = {
            "agent_host": {"model_backend": {"kind": "router", "router_id": "rtr_123"}}
        }
        await session.commit()

    execution_service = SessionExecutionService(
        session_factory,
        message_service=MessageService(
            CostEventService(),
            lifecycle_webhook_service=AgentWebhookService(
                credential_cipher=InsecureTestCredentialCipher(),
                dispatcher=FakeWebhookDispatcher(),
                session_factory=session_factory,
            ),
        ),
        object_store=InMemoryObjectStore(),
        routing_base_url="https://routing.example/",
    )
    activities = _build_activities(
        session_factory,
        execution_service=execution_service,
    )

    prepared = await activities.prepare_session_execution(seeded["session_id"], "msg_1")

    assert prepared.llm_config_json == {
        "model": "dari/routing",
        "provider": "openrouter",
        "base_url": "https://routing.example/rtr_123",
        "headers": {"X-Dari-Organization-Id": "org_123"},
    }
    assert prepared.llm_retry_policy_json == {
        "maximum_attempts": 3,
        "initial_interval_seconds": 1,
        "backoff_coefficient": 2.0,
        "maximum_interval_seconds": 30,
    }


@pytest.mark.asyncio
async def test_prepare_session_execution_builds_managed_skills_payload(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seeded = await _seed_session_context(session_factory)
    object_store = InMemoryObjectStore()
    await object_store.write_object(
        bucket="test-source-snapshots",
        object_key="bundles/agent.tar.gz",
        content_type="application/gzip",
        payload=_build_bundle_archive_with_skills(),
    )
    async with session_factory() as session:
        version = await session.get(Version, seeded["version_id"])
        assert version is not None
        version.source_snapshot_id = "src_123"
        version.manifest_json = {
            "name": "support-agent",
            "harness": "pi",
            "instructions": {"system": "prompts/system.md"},
            "llm": {"model": "openai/gpt-5.5"},
            "built_in_tools": [],
            "custom_tools": [],
            "sandbox": {
                "provider": "e2b",
                "provider_api_key_secret": "E2B_API_KEY",
                "dockerfile": "Dockerfile",
            },
            "skills": [
                {
                    "name": "review",
                    "source_path": "skills/review",
                    "skill_file": "skills/review/SKILL.md",
                    "description": "Review code changes.",
                }
            ],
        }
        session.add(
            SourceSnapshot(
                id="src_123",
                organization_id="org_123",
                status=SourceSnapshotStatus.READY,
                storage_provider=StorageProvider.GCS,
                bucket="test-source-snapshots",
                object_key="bundles/agent.tar.gz",
                archive_sha256="sha256",
                size_bytes=123,
                archive_format=ArchiveFormat.TAR_GZ,
                failure_reason=None,
                metadata_json=None,
                origin=SourceSnapshotOrigin.LOCAL_CLI,
                created_by_api_key_id=None,
                uploaded_at=datetime.now(tz=UTC),
                verified_at=datetime.now(tz=UTC),
            )
        )
        await session.commit()

    activities = _build_activities(
        session_factory,
        object_store=object_store,
    )

    prepared = await activities.prepare_session_execution(seeded["session_id"], "msg_1")

    assert prepared.managed_skills == (
        RuntimeManagedSkill(
            name="review",
            description="Review code changes.",
            location=".dari/agent-resources/source-bundle/skills/review/SKILL.md",
            base_dir=".dari/agent-resources/source-bundle/skills/review",
            content="Review the current code changes.",
            disable_model_invocation=False,
        ),
    )


@pytest.mark.asyncio
async def test_prepare_session_execution_builds_host_custom_tool_payload(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seeded = await _seed_session_context(session_factory)
    object_store = InMemoryObjectStore()
    await object_store.write_object(
        bucket="test-source-snapshots",
        object_key="bundles/agent.tar.gz",
        content_type="application/gzip",
        payload=_build_bundle_archive_with_custom_tool(),
    )
    async with session_factory() as session:
        version = await session.get(Version, seeded["version_id"])
        assert version is not None
        version.source_snapshot_id = "src_tool_123"
        version.manifest_json = {
            "name": "support-agent",
            "harness": "pi",
            "instructions": {"system": "prompts/system.md"},
            "llm": {"model": "openai/gpt-5.5"},
            "built_in_tools": [],
            "sandbox": {
                "provider": "e2b",
                "provider_api_key_secret": "E2B_API_KEY",
                "dockerfile": "Dockerfile",
            },
            "custom_tools": [
                {
                    "name": "repo_search",
                    "source_name": "repo_search",
                    "source_path": "tools/repo_search",
                    "description": "Search the repository for matching content.",
                    "input_schema": "tools/repo_search/input.schema.json",
                    "runtime": "typescript",
                    "handler": "tools/repo_search/handler.ts:main",
                    "execution_mode": "main",
                    "retry_policy": {
                        "maximum_attempts": 4,
                        "initial_interval_seconds": 2,
                        "backoff_coefficient": 3.0,
                        "maximum_interval_seconds": 10,
                    },
                    "timeout_seconds": 45,
                },
                {
                    "name": "local_only",
                    "source_name": "local_only",
                    "source_path": "tools/local_only",
                    "description": "Caller-executed tool that should not be registered as a host tool.",
                    "input_schema": "tools/local_only/input.schema.json",
                    "execution_mode": "external",
                },
            ],
        }
        session.add(
            SourceSnapshot(
                id="src_tool_123",
                organization_id="org_123",
                status=SourceSnapshotStatus.READY,
                storage_provider=StorageProvider.GCS,
                bucket="test-source-snapshots",
                object_key="bundles/agent.tar.gz",
                archive_sha256="sha256",
                size_bytes=123,
                archive_format=ArchiveFormat.TAR_GZ,
                failure_reason=None,
                metadata_json=None,
                origin=SourceSnapshotOrigin.LOCAL_CLI,
                created_by_api_key_id=None,
                uploaded_at=datetime.now(tz=UTC),
                verified_at=datetime.now(tz=UTC),
            )
        )
        await session.commit()

    activities = _build_activities(
        session_factory,
        object_store=object_store,
    )

    prepared = await activities.prepare_session_execution(seeded["session_id"], "msg_1")

    assert prepared.host_custom_tools == (
        RuntimeHostCustomTool(
            name="repo_search",
            description="Search the repository for matching content.",
            input_schema_json={
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
            runtime="typescript",
            handler="tools/repo_search/handler.ts:main",
            retry_policy_json={
                "maximum_attempts": 4,
                "initial_interval_seconds": 2,
                "backoff_coefficient": 3.0,
                "maximum_interval_seconds": 10,
            },
            timeout_seconds=45,
        ),
    )


@pytest.mark.asyncio
async def test_prepare_session_execution_enriches_file_message_parts(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    object_store = InMemoryObjectStore()
    seeded = await _seed_session_context(
        session_factory,
        message_parts=(
            [
                {"type": "text", "text": "inspect the attachment"},
                {"type": "file", "file_id": "file_123"},
            ],
        ),
    )
    await object_store.write_object(
        bucket="files-bucket",
        object_key="files/file_123",
        content_type="text/plain",
        payload=b"hello from upload",
    )
    async with session_factory() as session:
        session.add(
            File(
                id="file_123",
                filename="notes.txt",
                size_bytes=17,
                content_type="text/plain",
                bucket="files-bucket",
                storage_key="files/file_123",
                created_by_principal_id="org_123",
            )
        )
        await session.commit()

    activities = _build_activities(session_factory, object_store=object_store)

    prepared = await activities.prepare_session_execution(seeded["session_id"], "msg_1")

    assert prepared.message_parts == [
        {"type": "text", "text": "inspect the attachment"},
        {
            "type": "file",
            "file_id": "file_123",
            "filename": "notes.txt",
            "content_type": "text/plain",
            "size_bytes": 17,
            "bucket": "files-bucket",
            "storage_key": "files/file_123",
            "workspace_path": ".dari/uploads/file_123/notes.txt",
        },
    ]


@pytest.mark.asyncio
async def test_prepare_session_execution_enriches_image_message_parts(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    object_store = InMemoryObjectStore()
    image_bytes = b"\x89PNG\r\n\x1a\nfake"
    seeded = await _seed_session_context(
        session_factory,
        message_parts=(([{"type": "image", "file_id": "file_img"}]),),
    )
    await object_store.write_object(
        bucket="files-bucket",
        object_key="files/file_img",
        content_type="image/png",
        payload=image_bytes,
    )
    async with session_factory() as session:
        session.add(
            File(
                id="file_img",
                filename="diagram.png",
                size_bytes=len(image_bytes),
                content_type="image/png",
                bucket="files-bucket",
                storage_key="files/file_img",
                created_by_principal_id="org_123",
            )
        )
        await session.commit()

    activities = _build_activities(session_factory, object_store=object_store)

    prepared = await activities.prepare_session_execution(seeded["session_id"], "msg_1")

    assert prepared.message_parts == [
        {
            "type": "image",
            "file_id": "file_img",
            "filename": "diagram.png",
            "content_type": "image/png",
            "size_bytes": len(image_bytes),
            "bucket": "files-bucket",
            "storage_key": "files/file_img",
            "workspace_path": ".dari/uploads/file_img/diagram.png",
            "mimeType": "image/png",
        }
    ]


@pytest.mark.asyncio
async def test_prepare_session_execution_rejects_unsupported_image_content_type(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    object_store = InMemoryObjectStore()
    seeded = await _seed_session_context(
        session_factory,
        message_parts=(([{"type": "image", "file_id": "file_bad"}]),),
    )
    await object_store.write_object(
        bucket="files-bucket",
        object_key="files/file_bad",
        content_type="application/pdf",
        payload=b"%PDF-1.7",
    )
    async with session_factory() as session:
        session.add(
            File(
                id="file_bad",
                filename="scan.pdf",
                size_bytes=8,
                content_type="application/pdf",
                bucket="files-bucket",
                storage_key="files/file_bad",
                created_by_principal_id="org_123",
            )
        )
        await session.commit()

    activities = _build_activities(session_factory, object_store=object_store)

    with pytest.raises(RuntimeError, match="image attachments require one of"):
        await activities.prepare_session_execution(seeded["session_id"], "msg_1")


@pytest.mark.asyncio
async def test_prepare_session_execution_sniffs_image_content_type_when_metadata_is_generic(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    object_store = InMemoryObjectStore()
    image_bytes = b"\x89PNG\r\n\x1a\nfake"
    seeded = await _seed_session_context(
        session_factory,
        message_parts=(([{"type": "image", "file_id": "file_generic"}]),),
    )
    await object_store.write_object(
        bucket="files-bucket",
        object_key="files/file_generic",
        content_type="application/octet-stream",
        payload=image_bytes,
    )
    async with session_factory() as session:
        session.add(
            File(
                id="file_generic",
                filename="diagram.png",
                size_bytes=len(image_bytes),
                content_type="application/octet-stream",
                bucket="files-bucket",
                storage_key="files/file_generic",
                created_by_principal_id="org_123",
            )
        )
        await session.commit()

    activities = _build_activities(session_factory, object_store=object_store)

    prepared = await activities.prepare_session_execution(seeded["session_id"], "msg_1")

    assert prepared.message_parts == [
        {
            "type": "image",
            "file_id": "file_generic",
            "filename": "diagram.png",
            "content_type": "image/png",
            "size_bytes": len(image_bytes),
            "bucket": "files-bucket",
            "storage_key": "files/file_generic",
            "workspace_path": ".dari/uploads/file_generic/diagram.png",
            "mimeType": "image/png",
        }
    ]


@pytest.mark.asyncio
async def test_provision_session_sandbox_loads_context_from_ids(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seeded = await _seed_session_context(session_factory)
    fake_executor = FakeSandboxToolExecutor()
    activities = _build_activities(
        session_factory,
        sandbox_tool_executor=fake_executor,
    )

    result = await activities.provision_session_sandbox(seeded["session_id"], "msg_1")

    assert result is None
    assert len(fake_executor.acquire_calls) == 1
    prepared = fake_executor.acquire_calls[0]
    assert prepared.session_id == seeded["session_id"]
    assert prepared.message_id == "msg_1"
    assert prepared.version_id == seeded["version_id"]


@pytest.mark.asyncio
async def test_persist_runtime_progress_activity_updates_runtime_state(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seeded = await _seed_session_context(session_factory)
    activities = _build_activities(session_factory)
    state_ref = RuntimeStateRef(
        bucket="workflow-snapshots",
        object_key="sessions/sess_123/snapshots/1.json",
    )

    await activities.persist_runtime_progress(
        seeded["session_id"],
        "msg_1",
        state_ref,
        (
            SessionTurnEvent(
                event_type="assistant.message_completed",
                data={"content": [{"type": "text", "text": "hi"}]},
            ),
        ),
    )

    async with session_factory() as session:
        runtime_state = await session.get(SessionRuntimeState, seeded["session_id"])
        events = (
            await session.scalars(
                select(SessionEvent).where(SessionEvent.message_id == "msg_1")
            )
        ).all()

    assert runtime_state is not None
    assert runtime_state.state_bucket == state_ref.bucket
    assert runtime_state.state_object_key == state_ref.object_key
    assert [(event.event_type, event.data) for event in events] == [
        ("assistant.message_completed", {"content": [{"type": "text", "text": "hi"}]})
    ]


@pytest.mark.asyncio
async def test_persist_runtime_progress_activity_is_idempotent_for_same_state(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seeded = await _seed_session_context(session_factory)
    activities = _build_activities(session_factory)
    state_ref = RuntimeStateRef(
        bucket="workflow-snapshots",
        object_key="sessions/sess_123/snapshots/1.json",
    )
    event = SessionTurnEvent(
        event_type="assistant.message_completed",
        data={"content": [{"type": "text", "text": "hi"}]},
    )

    await activities.persist_runtime_progress(
        seeded["session_id"],
        "msg_1",
        state_ref,
        (event,),
    )
    await activities.persist_runtime_progress(
        seeded["session_id"],
        "msg_1",
        state_ref,
        (event,),
    )

    async with session_factory() as session:
        events = (
            await session.scalars(
                select(SessionEvent).where(SessionEvent.message_id == "msg_1")
            )
        ).all()

    assert [(event.event_type, event.data) for event in events] == [
        ("assistant.message_completed", {"content": [{"type": "text", "text": "hi"}]})
    ]


@pytest.mark.asyncio
async def test_complete_processed_message_rolls_back_runtime_state_after_failed_turn(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seeded = await _seed_session_context(
        session_factory,
        session_status=SessionStatus.RUNNING,
        message_statuses=(MessageStatus.RUNNING,),
    )
    async with session_factory() as session:
        session.add(
            SessionRuntimeState(
                session_id=seeded["session_id"],
                harness_kind="pi",
                state_bucket="workflow-snapshots",
                state_object_key="sessions/sess_123/snapshots/tool-call.json",
                updated_at=datetime.now(tz=UTC),
            )
        )
        await session.commit()

    activities = _build_activities(session_factory)

    await activities.complete_processed_message(
        seeded["session_id"],
        "msg_1",
        SessionTurnResult(
            status="failed",
            output={"error": {"message": "activity StartToClose timeout"}},
            rollback_state_ref=RuntimeStateRef(
                bucket="workflow-snapshots",
                object_key="sessions/sess_123/snapshots/before-turn.json",
            ),
        ),
    )

    async with session_factory() as session:
        runtime_state = await session.get(SessionRuntimeState, seeded["session_id"])
        message = await session.get(Message, "msg_1")

    assert runtime_state is not None
    assert runtime_state.state_bucket == "workflow-snapshots"
    assert (
        runtime_state.state_object_key == "sessions/sess_123/snapshots/before-turn.json"
    )
    assert message is not None
    assert message.status == MessageStatus.FAILED.value


@pytest.mark.asyncio
async def test_complete_processed_message_clears_runtime_state_without_rollback_ref(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seeded = await _seed_session_context(
        session_factory,
        session_status=SessionStatus.RUNNING,
        message_statuses=(MessageStatus.RUNNING,),
    )
    async with session_factory() as session:
        session.add(
            SessionRuntimeState(
                session_id=seeded["session_id"],
                harness_kind="pi",
                state_bucket="workflow-snapshots",
                state_object_key="sessions/sess_123/snapshots/tool-call.json",
                updated_at=datetime.now(tz=UTC),
            )
        )
        await session.commit()

    activities = _build_activities(session_factory)

    await activities.complete_processed_message(
        seeded["session_id"],
        "msg_1",
        SessionTurnResult(
            status="failed",
            output={"error": {"message": "activity StartToClose timeout"}},
        ),
    )

    async with session_factory() as session:
        runtime_state = await session.get(SessionRuntimeState, seeded["session_id"])

    assert runtime_state is not None
    assert runtime_state.state_bucket is None
    assert runtime_state.state_object_key is None


@pytest.mark.asyncio
async def test_complete_processed_message_ignores_runtime_state_rollback_failure(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seeded = await _seed_session_context(
        session_factory,
        session_status=SessionStatus.RUNNING,
        message_statuses=(MessageStatus.RUNNING,),
    )
    activities = _build_activities(session_factory)

    async def fail_rollback(
        *,
        session_id: str,
        state_ref: RuntimeStateRef | None,
    ) -> None:
        del session_id, state_ref
        raise RuntimeError("snapshot rollback unavailable")

    monkeypatch.setattr(
        activities._execution_service,
        "_rollback_runtime_state",
        fail_rollback,
    )

    completed = await activities.complete_processed_message(
        seeded["session_id"],
        "msg_1",
        SessionTurnResult(
            status="failed",
            output={"error": {"message": "activity StartToClose timeout"}},
        ),
    )

    async with session_factory() as session:
        message = await session.get(Message, "msg_1")

    assert completed.status is MessageStatus.FAILED
    assert message is not None
    assert message.status == MessageStatus.FAILED.value


@pytest.mark.asyncio
async def test_run_tool_call_loads_context_from_session_and_message_id(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_session_context(
        session_factory,
        message_statuses=(MessageStatus.RUNNING, MessageStatus.QUEUED),
        session_created_by_user_id="user_123",
    )
    fake_executor = FakeSandboxToolExecutor()
    activities = _build_activities(
        session_factory,
        sandbox_tool_executor=fake_executor,
    )
    request = RuntimeToolCallRequest(
        tool_call_id="tool_1",
        tool_name="read",
        raw_arguments={"filePath": "README.md"},
        args={"filePath": "README.md"},
    )

    result = await activities.run_tool_call("sess_123", "msg_1", request)

    assert len(fake_executor.calls) == 1
    prepared, called_request = fake_executor.calls[0]
    assert isinstance(prepared, PreparedSessionExecution)
    assert prepared.session_id == "sess_123"
    assert prepared.message_id == "msg_1"
    assert prepared.version_id == "ver_123"
    assert prepared.organization_id == "org_123"
    assert prepared.created_by_user_id == "user_123"
    assert called_request == request
    assert result.tool_call_id == "tool_1"
    assert result.is_error is False


@pytest.mark.asyncio
async def test_run_tool_call_wraps_host_custom_tool_errors(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seeded = await _seed_session_context(session_factory)
    object_store = InMemoryObjectStore()
    await object_store.write_object(
        bucket="test-source-snapshots",
        object_key="bundles/agent.tar.gz",
        content_type="application/gzip",
        payload=_build_bundle_archive_with_custom_tool(),
    )
    async with session_factory() as session:
        version = await session.get(Version, seeded["version_id"])
        assert version is not None
        version.source_snapshot_id = "src_tool_123"
        version.manifest_json = {
            "name": "support-agent",
            "harness": "pi",
            "instructions": {"system": "prompts/system.md"},
            "llm": {"model": "openai/gpt-5.5"},
            "built_in_tools": [],
            "sandbox": _DEFAULT_SANDBOX,
            "custom_tools": [
                {
                    "name": "repo_search",
                    "source_name": "repo_search",
                    "source_path": "tools/repo_search",
                    "description": "Search the repository for matching content.",
                    "input_schema": "tools/repo_search/input.schema.json",
                    "runtime": "typescript",
                    "handler": "tools/repo_search/handler.ts:main",
                    "execution_mode": "main",
                    "retries": 2,
                    "timeout_seconds": 45,
                }
            ],
        }
        session.add(
            SourceSnapshot(
                id="src_tool_123",
                organization_id="org_123",
                status=SourceSnapshotStatus.READY,
                storage_provider=StorageProvider.GCS,
                bucket="test-source-snapshots",
                object_key="bundles/agent.tar.gz",
                archive_sha256="sha256",
                size_bytes=123,
                archive_format=ArchiveFormat.TAR_GZ,
                failure_reason=None,
                metadata_json=None,
                origin=SourceSnapshotOrigin.LOCAL_CLI,
                created_by_api_key_id=None,
                uploaded_at=datetime.now(tz=UTC),
                verified_at=datetime.now(tz=UTC),
            )
        )
        await session.commit()

    error_result = {
        "content": [{"type": "text", "text": "boom"}],
        "details": {"error": "boom"},
    }
    execution_error = HostCustomToolExecutionError(
        tool_call_id="tool_custom_fail",
        tool_name="repo_search",
        result=error_result,
        retryable=True,
    )
    fake_executor = FakeSandboxToolExecutor(execution_error=execution_error)
    activities = _build_activities(
        session_factory,
        object_store=object_store,
        sandbox_tool_executor=fake_executor,
    )
    request = RuntimeToolCallRequest(
        tool_call_id="tool_custom_fail",
        tool_name="repo_search",
        raw_arguments={"query": "needle"},
        args={"query": "needle"},
    )

    with pytest.raises(ApplicationError) as exc_info:
        await activities.run_tool_call("sess_123", "msg_1", request)

    assert exc_info.value.type == "HostCustomToolError"
    assert exc_info.value.non_retryable is False
    assert exc_info.value.details == (
        {
            "tool_call_id": "tool_custom_fail",
            "tool_name": "repo_search",
            "result": error_result,
            "retryable": True,
        },
    )


@pytest.mark.asyncio
async def test_suspend_session_sandbox_if_present_delegates_to_manager(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seeded = await _seed_session_context(session_factory)
    async with session_factory() as session:
        session.add(
            SessionSandbox(
                id="ssbx_123",
                session_id=seeded["session_id"],
                version_id=seeded["version_id"],
                provider=ExecutionBackendProvider.E2B,
                status=SessionSandboxStatus.ACTIVE,
                provider_handle_json={"sandbox_id": "sandbox_123"},
                metadata_json=None,
            )
        )
        await session.commit()

    fake_manager = FakeSessionSandboxManager(suspend_calls=[])
    activities = _build_activities(
        session_factory,
        session_sandbox_manager=fake_manager,
    )

    await activities.suspend_session_sandbox_if_present(seeded["session_id"])

    assert fake_manager.suspend_calls == ["ssbx_123"]


@pytest.mark.asyncio
async def test_suspend_session_sandbox_if_present_noops_without_sandbox(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_session_context(session_factory)
    fake_manager = FakeSessionSandboxManager(suspend_calls=[])
    activities = _build_activities(
        session_factory,
        session_sandbox_manager=fake_manager,
    )

    await activities.suspend_session_sandbox_if_present("sess_123")

    assert fake_manager.suspend_calls == []


@pytest.mark.asyncio
async def test_record_provider_cost_delegates_to_cost_tracker(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seeded = await _seed_session_context(session_factory)
    fake_cost_tracker = FakeCostTracker()
    activities = _build_activities(session_factory, cost_tracker=fake_cost_tracker)

    await activities.record_provider_cost(
        str(seeded["session_id"]),
        "msg_1",
        RuntimeLlmCost(
            provider="openrouter",
            provider_request_id="or_req_123",
            model="anthropic/claude-sonnet-4.6",
            input_tokens=10,
            cached_input_tokens=2,
            reasoning_tokens=1,
            output_tokens=3,
            input_cost_usd="0.1",
            cached_input_cost_usd="0.01",
            reasoning_cost_usd="0.02",
            output_cost_usd="0.2",
            total_cost_usd="0.33",
            started_at="2026-04-29T00:00:00.000Z",
            ended_at="2026-04-29T00:00:01.000Z",
        ),
    )

    assert len(fake_cost_tracker.llm_calls) == 1
    call = fake_cost_tracker.llm_calls[0]
    assert call["cost"].model == "anthropic/claude-sonnet-4.6"
    assert call["cost"].managed is True
    assert isinstance(call["attribution"], CostAttribution)
    assert call["attribution"].session_id == seeded["session_id"]
    assert call["attribution"].message_id == "msg_1"


@pytest.mark.asyncio
async def test_record_provider_cost_noops_when_message_attribution_is_missing(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_session_context(session_factory)
    fake_cost_tracker = FakeCostTracker()
    activities = _build_activities(session_factory, cost_tracker=fake_cost_tracker)

    await activities.record_provider_cost(
        "sess_missing",
        "msg_1",
        RuntimeLlmCost(
            provider="openrouter",
            model="anthropic/claude-sonnet-4.6",
            input_tokens=10,
            cached_input_tokens=2,
            reasoning_tokens=1,
            output_tokens=3,
            total_cost_usd="0.33",
            started_at="2026-04-29T00:00:00.000Z",
            ended_at="2026-04-29T00:00:01.000Z",
        ),
    )

    assert fake_cost_tracker.llm_calls == []


@pytest.mark.asyncio
async def test_record_provider_cost_preserves_byok_cost_provenance(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seeded = await _seed_session_context(session_factory)
    fake_cost_tracker = FakeCostTracker()
    activities = _build_activities(session_factory, cost_tracker=fake_cost_tracker)

    await activities.record_provider_cost(
        str(seeded["session_id"]),
        "msg_1",
        RuntimeLlmCost(
            provider="openrouter",
            model="anthropic/claude-sonnet-4.6",
            input_tokens=10,
            cached_input_tokens=2,
            reasoning_tokens=1,
            output_tokens=3,
            total_cost_usd="0.33",
            started_at="2026-04-29T00:00:00.000Z",
            ended_at="2026-04-29T00:00:01.000Z",
            managed=False,
        ),
    )

    assert fake_cost_tracker.llm_calls[0]["cost"].managed is False


@pytest.mark.asyncio
async def test_record_provider_cost_rejects_invalid_timestamps(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seeded = await _seed_session_context(session_factory)
    activities = _build_activities(session_factory, cost_tracker=FakeCostTracker())

    with pytest.raises(RuntimeError, match="Expected ISO datetime"):
        await activities.record_provider_cost(
            str(seeded["session_id"]),
            "msg_1",
            RuntimeLlmCost(
                provider="openrouter",
                model="anthropic/claude-sonnet-4.6",
                input_tokens=10,
                cached_input_tokens=2,
                reasoning_tokens=1,
                output_tokens=3,
                total_cost_usd="0.33",
                started_at="not-a-date",
                ended_at="2026-04-29T00:00:01.000Z",
            ),
        )


@pytest.mark.asyncio
async def test_complete_processed_message_persists_terminal_state_and_session_idle(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seeded = await _seed_session_context(
        session_factory,
        session_status=SessionStatus.RUNNING,
        message_statuses=(MessageStatus.RUNNING,),
    )
    activities = _build_activities(session_factory)

    completed = await activities.complete_processed_message(
        seeded["session_id"],
        "msg_1",
        SessionTurnResult(
            status="completed",
            output={"parts": [{"type": "text", "text": "reply"}]},
            events=(
                SessionTurnEvent(
                    event_type="assistant.message_completed",
                    data={"content": [{"type": "text", "text": "reply"}]},
                ),
            ),
        ),
    )

    assert completed.status is MessageStatus.COMPLETED
    assert completed.output == {"parts": [{"type": "text", "text": "reply"}]}


@pytest.mark.asyncio
async def test_load_session_attribution_returns_user_and_org(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """The attribution helper reads created_by_user_id and organization_id."""
    from app.activities.support import load_session_attribution

    await _seed_session_context(
        session_factory,
        session_created_by_user_id="user_123",
    )

    async with session_factory() as session:
        attribution = await load_session_attribution(session, "sess_123")

    assert attribution.user_id == "user_123"
    assert attribution.organization_id == "org_123"


@pytest.mark.asyncio
async def test_load_session_attribution_missing_session_returns_none(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    from app.activities.support import load_session_attribution

    async with session_factory() as session:
        attribution = await load_session_attribution(session, "sess_missing")

    assert attribution.user_id is None
    assert attribution.organization_id is None


@pytest.mark.asyncio
async def test_prepare_session_execution_omits_host_only_attribution(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """The Pi loop bootstrap payload should not carry host attribution fields."""
    seeded = await _seed_session_context(
        session_factory,
        session_created_by_user_id="user_123",
    )
    activities = _build_activities(session_factory)

    prepared = await activities.prepare_session_execution(
        seeded["session_id"],
        "msg_1",
    )

    assert not hasattr(prepared, "created_by_user_id")
    assert not hasattr(prepared, "organization_id")
