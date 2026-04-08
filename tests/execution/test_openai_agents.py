from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
import json
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import StaticPool

from agent_host.contracts import MessageResponse
from agent_host.db import (
    Agent,
    Organization,
    OrganizationMembership,
    Session,
    User,
    Version,
    metadata,
)
from agent_host.domain import MessageStatus, OrganizationRole
from agent_host.execution import OpenAIAgentsAdapter, SandboxCommandResult


async def build_runtime_context(
    *,
    manifest: dict[str, Any],
) -> tuple[async_sessionmaker[AsyncSession], AsyncEngine]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        user = User(
            id="usr_123",
            supabase_user_id="sup_123",
            email="owner@example.test",
            display_name="Owner",
        )
        organization = Organization(
            id="org_123",
            name="Support",
            slug="support",
            created_by_user_id=user.id,
        )
        membership = OrganizationMembership(
            organization_id=organization.id,
            user_id=user.id,
            role=OrganizationRole.OWNER,
        )
        agent = Agent(
            id="agt_123",
            name="support-agent",
            organization_id=organization.id,
            active_version_id="ver_123",
        )
        version = Version(
            id="ver_123",
            agent_id=agent.id,
            manifest_json=manifest,
            source_bundle_key="bundles/ver_123.tar.gz",
            created_by_api_key_id=None,
        )
        session_record = Session(
            id="sess_123",
            organization_id=organization.id,
            agent_id=agent.id,
            version_id=version.id,
            last_message_id="msg_123",
            last_message_status=MessageStatus.RUNNING.value,
        )
        session.add_all(
            [user, organization, membership, agent, version, session_record]
        )
        await session.commit()
    return session_factory, engine


def build_message(
    *,
    parts: list[dict[str, object]] | None = None,
    metadata: dict[str, object] | None = None,
) -> MessageResponse:
    return MessageResponse(
        id="msg_123",
        session_id="sess_123",
        sequence_number=1,
        parts=parts or [{"type": "text", "text": "hello from sandbox"}],
        metadata=metadata,
        status=MessageStatus.RUNNING,
        attempt=1,
        output=None,
        created_at=datetime.now(tz=UTC),
        completed_at=None,
    )


@dataclass(slots=True)
class CreatedSandboxCall:
    envs: dict[str, str]
    metadata: dict[str, str]
    timeout_seconds: int


class CapturingRuntimeSandbox:
    backend_name = "local"
    workspace_root = "/workspace"

    def __init__(
        self,
        *,
        sandbox_id: str = "sandbox_123",
        command_result: SandboxCommandResult | None = None,
    ) -> None:
        self.sandbox_id = sandbox_id
        self.command_result = command_result or SandboxCommandResult(
            exit_code=0,
            stdout=(
                "Executing OpenAI Agents adapter in sandbox\n"
                '__DARI_RESULT__{"output":{"parts":[{"type":"text","text":"ok"}]}}\n'
            ),
            stderr="",
        )
        self.last_command: tuple[str, ...] | None = None
        self.last_envs: dict[str, str] | None = None
        self.closed = False

    async def write_file(self, path: str, data: bytes) -> None:
        del path, data

    async def read_file(self, path: str) -> bytes:
        del path
        raise FileNotFoundError

    async def list_directory(self, path: str = "") -> list[object]:
        del path
        return []

    async def list_tree(self, path: str = "") -> list[object]:
        del path
        return []

    async def run_command(
        self,
        *,
        command: tuple[str, ...],
        envs: dict[str, str],
        timeout_seconds: float,
    ) -> SandboxCommandResult:
        del timeout_seconds
        self.last_command = tuple(command)
        self.last_envs = dict(envs)
        return self.command_result

    async def close(self) -> None:
        self.closed = True


class CapturingSandboxProvider:
    def __init__(self, sandbox: CapturingRuntimeSandbox | None = None) -> None:
        self.sandbox = sandbox or CapturingRuntimeSandbox()
        self.calls: list[CreatedSandboxCall] = []

    async def create_sandbox(
        self,
        *,
        session_id: str,
        message_id: str,
        attempt: int,
        envs: dict[str, str],
        metadata: dict[str, str],
        timeout_seconds: int,
    ) -> CapturingRuntimeSandbox:
        del session_id, message_id, attempt
        self.calls.append(
            CreatedSandboxCall(
                envs=dict(envs),
                metadata=dict(metadata),
                timeout_seconds=timeout_seconds,
            )
        )
        return self.sandbox

    async def connect_sandbox(
        self,
        *,
        sandbox_id: str,
        timeout_seconds: int | None = None,
    ) -> CapturingRuntimeSandbox | None:
        del timeout_seconds
        if sandbox_id != self.sandbox.sandbox_id:
            return None
        return self.sandbox


class RecordingWorkspaceStore:
    def __init__(self) -> None:
        self.restore_calls = 0
        self.persist_calls = 0

    async def restore_workspace(self, *, session_id: str, sandbox) -> None:  # noqa: ANN001
        del session_id, sandbox
        self.restore_calls += 1

    async def persist_workspace(self, *, session_id: str, sandbox) -> None:  # noqa: ANN001
        del session_id, sandbox
        self.persist_calls += 1

    async def list_directory(
        self,
        *,
        session_id: str,
        path: str = "",
    ) -> object:
        del session_id, path
        raise NotImplementedError


class FailingRestoreWorkspaceStore(RecordingWorkspaceStore):
    async def restore_workspace(self, *, session_id: str, sandbox) -> None:  # noqa: ANN001
        await super().restore_workspace(session_id=session_id, sandbox=sandbox)
        raise RuntimeError("restore failed after partial workspace load")


@pytest.mark.asyncio
async def test_openai_agents_adapter_injects_manifest_env_and_platform_metadata() -> (
    None
):
    manifest = {
        "name": "support-agent",
        "sdk": "openai-agents",
        "entrypoint": "agent.py:agent",
        "env": {"APP_ENV": "production"},
        "runtime": {"timeout_seconds": 123},
    }
    session_factory, engine = await build_runtime_context(manifest=manifest)
    sandbox_provider = CapturingSandboxProvider()
    workspace_store = RecordingWorkspaceStore()
    adapter = OpenAIAgentsAdapter(
        session_factory,
        sandbox_provider=sandbox_provider,
        workspace_store=workspace_store,
    )

    result = await adapter(build_message(metadata={"ticket_id": "T-1"}))

    assert result.status == "completed"
    assert len(sandbox_provider.calls) == 1
    created = sandbox_provider.calls[0]
    assert created.timeout_seconds == 123
    assert created.metadata == {"version_id": "ver_123"}
    assert created.envs["APP_ENV"] == "production"
    assert created.envs["DARI_ATTEMPT"] == "1"
    assert created.envs["DARI_ENTRYPOINT"] == "agent.py:agent"
    assert created.envs["DARI_MESSAGE_ID"] == "msg_123"
    assert created.envs["DARI_RUNTIME_SDK"] == "openai-agents"
    assert created.envs["DARI_SESSION_ID"] == "sess_123"
    assert created.envs["DARI_VERSION_ID"] == "ver_123"
    assert json.loads(created.envs["DARI_WORK_ITEM_JSON"]) == {
        "id": "msg_123",
        "parts": [{"type": "text", "text": "hello from sandbox"}],
        "metadata": {"ticket_id": "T-1"},
    }
    assert sandbox_provider.sandbox.last_command is not None
    assert sandbox_provider.sandbox.last_command[:2] == ("python", "-c")
    assert sandbox_provider.sandbox.last_envs == created.envs
    assert workspace_store.restore_calls == 1
    assert workspace_store.persist_calls == 1
    assert sandbox_provider.sandbox.closed is True

    await engine.dispose()


@pytest.mark.asyncio
async def test_openai_agents_adapter_rejects_manifest_runtime_secrets_for_now() -> None:
    manifest = {
        "name": "support-agent",
        "sdk": "openai-agents",
        "entrypoint": "agent.py:agent",
        "secrets": ["OPENAI_API_KEY"],
    }
    session_factory, engine = await build_runtime_context(manifest=manifest)
    sandbox_provider = CapturingSandboxProvider()
    workspace_store = RecordingWorkspaceStore()
    adapter = OpenAIAgentsAdapter(
        session_factory,
        sandbox_provider=sandbox_provider,
        workspace_store=workspace_store,
    )

    result = await adapter(build_message(parts=[{"type": "text", "text": "hello"}]))

    assert result.status == "failed"
    assert result.output == {
        "error": {
            "message": (
                "Runtime secret injection is not implemented yet for declared "
                "manifest secrets: OPENAI_API_KEY."
            )
        }
    }
    assert sandbox_provider.calls == []
    assert workspace_store.restore_calls == 0
    assert workspace_store.persist_calls == 0

    await engine.dispose()


@pytest.mark.asyncio
async def test_openai_agents_adapter_rejects_manifest_timeout_above_budget() -> None:
    manifest = {
        "name": "support-agent",
        "sdk": "openai-agents",
        "entrypoint": "agent.py:agent",
        "runtime": {"timeout_seconds": 9999},
    }
    session_factory, engine = await build_runtime_context(manifest=manifest)
    sandbox_provider = CapturingSandboxProvider()
    workspace_store = RecordingWorkspaceStore()
    adapter = OpenAIAgentsAdapter(
        session_factory,
        sandbox_provider=sandbox_provider,
        workspace_store=workspace_store,
        default_timeout_seconds=300,
    )

    result = await adapter(build_message(parts=[{"type": "text", "text": "hello"}]))

    assert result.status == "failed"
    assert result.output == {
        "error": {
            "message": "Manifest runtime timeout exceeds the worker sandbox timeout."
        }
    }
    assert sandbox_provider.calls == []

    await engine.dispose()


@pytest.mark.asyncio
async def test_openai_agents_adapter_preserves_workspace_on_failed_command() -> None:
    manifest = {
        "name": "support-agent",
        "sdk": "openai-agents",
        "entrypoint": "agent.py:agent",
    }
    session_factory, engine = await build_runtime_context(manifest=manifest)
    sandbox_provider = CapturingSandboxProvider(
        sandbox=CapturingRuntimeSandbox(
            command_result=SandboxCommandResult(
                exit_code=1,
                stdout="runtime exploded\n",
                stderr="traceback details",
            )
        )
    )
    workspace_store = RecordingWorkspaceStore()
    adapter = OpenAIAgentsAdapter(
        session_factory,
        sandbox_provider=sandbox_provider,
        workspace_store=workspace_store,
    )

    result = await adapter(build_message(parts=[{"type": "text", "text": "hello"}]))

    assert result.status == "failed"
    assert workspace_store.restore_calls == 1
    assert workspace_store.persist_calls == 1
    assert sandbox_provider.sandbox.closed is True

    await engine.dispose()


@pytest.mark.asyncio
async def test_openai_agents_adapter_does_not_persist_after_restore_failure() -> None:
    manifest = {
        "name": "support-agent",
        "sdk": "openai-agents",
        "entrypoint": "agent.py:agent",
    }
    session_factory, engine = await build_runtime_context(manifest=manifest)
    sandbox_provider = CapturingSandboxProvider()
    workspace_store = FailingRestoreWorkspaceStore()
    adapter = OpenAIAgentsAdapter(
        session_factory,
        sandbox_provider=sandbox_provider,
        workspace_store=workspace_store,
    )

    result = await adapter(build_message(parts=[{"type": "text", "text": "hello"}]))

    assert result.status == "failed"
    assert result.output == {
        "error": {"message": "restore failed after partial workspace load"}
    }
    assert workspace_store.restore_calls == 1
    assert workspace_store.persist_calls == 0
    assert sandbox_provider.sandbox.closed is True

    await engine.dispose()
