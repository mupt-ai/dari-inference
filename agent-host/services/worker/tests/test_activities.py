from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import io
import tarfile
from typing import get_type_hints

import pytest
import yaml
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool
from temporalio.converter import default

from agent_host.application import MessageService, SessionExecutionService
from agent_host.contracts import (
    PiCompactionResult,
    PiCompletedToolCall,
    PiManagedCustomTool,
    PiManagedSkill,
    PiNormalizedAssistantEvent,
    PiPreparedCompactionRequest,
    PiPreparedProviderRequest,
    PiProviderCallRequest,
    PiProviderCallResult,
    PiToolExecutionContext,
    PiToolExecutionRequest,
    PiWorkflowSnapshotRef,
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
from agent_host.execution import InMemoryObjectStore, SessionSandboxAcquireResult
from app.activities import SessionWorkflowActivities


class FakePiOpenAIResponsesExecutor:
    def __init__(self) -> None:
        self.provider_calls: list[tuple[str, PiPreparedProviderRequest]] = []
        self.compaction_calls: list[tuple[str, PiPreparedCompactionRequest]] = []

    async def execute_prepared_provider_request(
        self,
        *,
        session_id: str,
        provider_request: PiPreparedProviderRequest,
    ) -> tuple[PiNormalizedAssistantEvent, ...]:
        self.provider_calls.append((session_id, provider_request))
        return (
            PiNormalizedAssistantEvent(event_json={"type": "start"}),
            PiNormalizedAssistantEvent(
                event_json={"type": "text_start", "contentIndex": 0}
            ),
            PiNormalizedAssistantEvent(
                event_json={
                    "type": "text_delta",
                    "contentIndex": 0,
                    "delta": "hello",
                }
            ),
            PiNormalizedAssistantEvent(
                event_json={"type": "text_end", "contentIndex": 0}
            ),
            PiNormalizedAssistantEvent(
                event_json={
                    "type": "done",
                    "reason": "stop",
                    "usage": {"inputTokens": 1, "outputTokens": 2, "totalTokens": 3},
                }
            ),
        )

    async def execute_prepared_compaction_request(
        self,
        *,
        session_id: str,
        compaction_request: PiPreparedCompactionRequest,
    ) -> PiCompactionResult:
        self.compaction_calls.append((session_id, compaction_request))
        return PiCompactionResult(result_json={"summary": "compact"})


class FakePiToolSandboxExecutor:
    def __init__(self) -> None:
        self.calls: list[
            tuple[
                PiToolExecutionContext | PreparedSessionExecution,
                PiToolExecutionRequest,
            ]
        ] = []
        self.acquire_calls: list[PreparedSessionExecution] = []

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
        tool_context: PiToolExecutionContext | None = None,
        prepared: PreparedSessionExecution | None = None,
        request: PiToolExecutionRequest,
    ):
        self.calls.append(((prepared or tool_context), request))
        return PiCompletedToolCall(
            tool_call_id=request.tool_call_id,
            result={"content": [{"type": "text", "text": "hello"}]},
            is_error=False,
        )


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
    pi_openai_responses_executor: FakePiOpenAIResponsesExecutor | None = None,
    pi_tool_sandbox_executor: FakePiToolSandboxExecutor | None = None,
    session_sandbox_manager: FakeSessionSandboxManager | None = None,
    object_store: InMemoryObjectStore | None = None,
) -> SessionWorkflowActivities:
    return SessionWorkflowActivities(
        session_factory=session_factory,
        execution_service=SessionExecutionService(
            session_factory,
            message_service=MessageService(),
            object_store=object_store or InMemoryObjectStore(),
        ),
        pi_openai_responses_executor=(
            pi_openai_responses_executor or FakePiOpenAIResponsesExecutor()
        ),
        pi_tool_sandbox_executor=(
            pi_tool_sandbox_executor or FakePiToolSandboxExecutor()
        ),
        session_sandbox_manager=(
            session_sandbox_manager or FakeSessionSandboxManager(suspend_calls=[])
        ),
    )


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
            "sandbox": _DEFAULT_SANDBOX,
            "tools": [
                {"name": "repo_search", "path": "tools/repo_search", "kind": "main"}
            ],
        }
        repo_search_tool = {
            "name": "repo_search",
            "description": "Search the repository for matching content.",
            "input_schema": "input.schema.json",
            "runtime": "typescript",
            "handler": "handler.ts:main",
            "retries": 2,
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
async def test_prepare_session_execution_includes_snapshot_ref(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seeded = await _seed_session_context(session_factory)
    async with session_factory() as session:
        session.add(
            SessionRuntimeState(
                session_id=seeded["session_id"],
                runtime_kind="pi",
                snapshot_bucket="runtime-state-test",
                snapshot_object_key="session-runtimes/pi/sess_123/workflow-snapshot.json",
            )
        )
        await session.commit()

    activities = _build_activities(session_factory)

    prepared = await activities.prepare_session_execution(seeded["session_id"], "msg_1")

    assert prepared.snapshot_ref == PiWorkflowSnapshotRef(
        bucket="runtime-state-test",
        object_key="session-runtimes/pi/sess_123/workflow-snapshot.json",
    )
    assert prepared.llm_config_json is None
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
        "api_key_secret": "COMPAT_API_KEY",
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
        PiManagedSkill(
            name="review",
            description="Review code changes.",
            location=".dari/agent-resources/source-bundle/skills/review/SKILL.md",
            base_dir=".dari/agent-resources/source-bundle/skills/review",
            content="Review the current code changes.",
            disable_model_invocation=False,
        ),
    )


@pytest.mark.asyncio
async def test_prepare_session_execution_builds_managed_custom_tool_payload(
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
                    "retries": 2,
                    "timeout_seconds": 45,
                },
                {
                    "name": "local_only",
                    "source_name": "local_only",
                    "source_path": "tools/local_only",
                    "description": "Client-side tool that should not be registered.",
                    "input_schema": "tools/local_only/input.schema.json",
                    "runtime": "typescript",
                    "handler": "tools/local_only/handler.ts:main",
                    "execution_mode": "client",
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

    assert prepared.managed_custom_tools == (
        PiManagedCustomTool(
            name="repo_search",
            description="Search the repository for matching content.",
            input_schema_json={
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
            runtime="typescript",
            handler="tools/repo_search/handler.ts:main",
            retries=2,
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
async def test_provision_session_sandbox_returns_updated_prepared_payload(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    fake_executor = FakePiToolSandboxExecutor()
    activities = _build_activities(
        session_factory,
        pi_tool_sandbox_executor=fake_executor,
    )
    prepared = PreparedSessionExecution(
        session_id="sess_123",
        message_id="msg_1",
        attempt=1,
        version_id="ver_123",
        message_parts=[{"type": "text", "text": "hello"}],
        version_runtime_metadata_json={"agent_host": {"execution_backend": "worker"}},
    )

    updated = await activities.provision_session_sandbox(prepared)

    assert fake_executor.acquire_calls == [prepared]
    assert updated == prepared.with_session_sandbox_id("ssbx_123")


@pytest.mark.asyncio
async def test_persist_pi_kernel_progress_activity_updates_runtime_state(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seeded = await _seed_session_context(session_factory)
    activities = _build_activities(session_factory)
    snapshot_ref = PiWorkflowSnapshotRef(
        bucket="workflow-snapshots",
        object_key="sessions/sess_123/snapshots/1.json",
    )

    await activities.persist_pi_kernel_progress(
        seeded["session_id"],
        "msg_1",
        snapshot_ref,
        (SessionTurnEvent(event_type="message.output.delta", data={"text": "hi"}),),
    )

    async with session_factory() as session:
        runtime_state = await session.get(SessionRuntimeState, seeded["session_id"])
        events = (
            await session.scalars(
                select(SessionEvent).where(SessionEvent.message_id == "msg_1")
            )
        ).all()

    assert runtime_state is not None
    assert runtime_state.snapshot_bucket == snapshot_ref.bucket
    assert runtime_state.snapshot_object_key == snapshot_ref.object_key
    assert [(event.event_type, event.data) for event in events] == [
        ("message.output.delta", {"text": "hi"})
    ]


@pytest.mark.asyncio
async def test_run_provider_call_delegates_to_executor(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    fake_executor = FakePiOpenAIResponsesExecutor()
    activities = _build_activities(
        session_factory,
        pi_openai_responses_executor=fake_executor,
    )

    request = PiProviderCallRequest(
        kind="provider",
        model_json={"api": "openai-responses"},
        context_json={"messages": []},
        options_json={},
    )
    result = await activities.run_provider_call("sess_123", request)

    assert fake_executor.provider_calls == [
        (
            "sess_123",
            PiPreparedProviderRequest(
                model_json={"api": "openai-responses"},
                context_json={"messages": []},
                options_json={},
            ),
        )
    ]
    assert result == PiProviderCallResult(
        kind="assistant_message",
        message_json={
            "role": "assistant",
            "content": [{"type": "text", "text": "hello"}],
            "stopReason": "stop",
            "usage": {"inputTokens": 1, "outputTokens": 2, "totalTokens": 3},
        },
    )


@pytest.mark.asyncio
async def test_run_tool_call_delegates_to_tool_executor(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    fake_executor = FakePiToolSandboxExecutor()
    activities = _build_activities(
        session_factory,
        pi_tool_sandbox_executor=fake_executor,
    )
    prepared = PreparedSessionExecution(
        session_id="sess_123",
        message_id="msg_1",
        attempt=1,
        version_id="ver_123",
        message_parts=[{"type": "text", "text": "hello"}],
        version_runtime_metadata_json={"agent_host": {"execution_backend": "worker"}},
    )
    request = PiToolExecutionRequest(
        tool_call_id="tool_1",
        tool_name="read",
        raw_arguments={"filePath": "README.md"},
        args={"filePath": "README.md"},
    )

    result = await activities.run_tool_call(prepared, request)

    assert fake_executor.calls == [
        (
            prepared,
            request,
        )
    ]
    assert result.tool_call_id == "tool_1"
    assert result.is_error is False


@pytest.mark.asyncio
async def test_run_tool_call_accepts_legacy_serialized_prepared_payload(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    fake_executor = FakePiToolSandboxExecutor()
    activities = _build_activities(
        session_factory,
        pi_tool_sandbox_executor=fake_executor,
    )
    legacy_payload = {
        "session_id": "sess_123",
        "message_id": "msg_1",
        "attempt": 1,
        "version_id": "ver_123",
        "manifest_json": {"harness": "pi", "sdk": "pi"},
        "message_parts": [{"type": "text", "text": "hello"}],
        "version_runtime_metadata_json": {
            "agent_host": {"execution_backend": "worker"}
        },
        "session_sandbox_id": "ssbx_123",
    }
    request = PiToolExecutionRequest(
        tool_call_id="tool_1",
        tool_name="read",
        raw_arguments={"filePath": "README.md"},
        args={"filePath": "README.md"},
    )

    await activities.run_tool_call(legacy_payload, request)

    assert fake_executor.calls == [
        (
            PreparedSessionExecution(
                session_id="sess_123",
                message_id="msg_1",
                attempt=1,
                version_id="ver_123",
                message_parts=[{"type": "text", "text": "hello"}],
                version_runtime_metadata_json={
                    "agent_host": {"execution_backend": "worker"}
                },
                session_sandbox_id="ssbx_123",
            ),
            request,
        )
    ]


def test_run_tool_call_type_hint_decodes_prepared_payload_as_prepared_execution() -> (
    None
):
    prepared = PreparedSessionExecution(
        session_id="sess_123",
        message_id="msg_1",
        attempt=1,
        version_id="ver_123",
        message_parts=[{"type": "text", "text": "hello"}],
        version_runtime_metadata_json={"agent_host": {"execution_backend": "worker"}},
        session_sandbox_id="ssbx_123",
        managed_custom_tools=(
            PiManagedCustomTool(
                name="repo_search",
                description="Search the repository for matching content.",
                input_schema_json={"type": "object"},
                runtime="python",
                handler="tools/repo_search/handler.py:main",
            ),
        ),
    )
    type_hint = get_type_hints(SessionWorkflowActivities.run_tool_call)["tool_context"]
    payloads = default().payload_converter.to_payloads([prepared])

    decoded = default().payload_converter.from_payloads(payloads, [type_hint])[0]

    assert isinstance(decoded, PreparedSessionExecution)
    assert decoded.managed_custom_tools == prepared.managed_custom_tools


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
                    event_type="message.output.delta",
                    data={"type": "text_delta", "text": "reply"},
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
    from app.activities import _load_session_attribution

    await _seed_session_context(
        session_factory,
        session_created_by_user_id="user_123",
    )

    async with session_factory() as session:
        attribution = await _load_session_attribution(session, "sess_123")

    assert attribution.user_id == "user_123"
    assert attribution.organization_id == "org_123"


@pytest.mark.asyncio
async def test_load_session_attribution_missing_session_returns_none(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    from app.activities import _load_session_attribution

    async with session_factory() as session:
        attribution = await _load_session_attribution(session, "sess_missing")

    assert attribution.user_id is None
    assert attribution.organization_id is None


@pytest.mark.asyncio
async def test_prepare_session_execution_carries_session_attribution(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """PreparedSessionExecution must propagate user/org for downstream events."""
    seeded = await _seed_session_context(
        session_factory,
        session_created_by_user_id="user_123",
    )
    activities = _build_activities(session_factory)

    prepared = await activities.prepare_session_execution(
        seeded["session_id"],
        "msg_1",
    )

    assert prepared.created_by_user_id == "user_123"
    assert prepared.organization_id == "org_123"
