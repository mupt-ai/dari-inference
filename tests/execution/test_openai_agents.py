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
from agent_host.execution import (
    ExecutionContext,
    OpenAIAgentsAdapter,
    SandboxCommandResult,
)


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
    adapter = OpenAIAgentsAdapter(
        session_factory,
        sandbox_provider=sandbox_provider,
    )

    result = await adapter(
        ExecutionContext(
            message=build_message(metadata={"ticket_id": "T-1"}),
            environment={},
        )
    )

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
    assert sandbox_provider.sandbox.closed is True

    await engine.dispose()


@pytest.mark.asyncio
async def test_openai_agents_adapter_launches_even_when_manifest_declares_secrets() -> (
    None
):
    manifest = {
        "name": "support-agent",
        "sdk": "openai-agents",
        "entrypoint": "agent.py:agent",
        "secrets": ["OPENAI_API_KEY"],
    }
    session_factory, engine = await build_runtime_context(manifest=manifest)
    sandbox_provider = CapturingSandboxProvider()
    adapter = OpenAIAgentsAdapter(
        session_factory,
        sandbox_provider=sandbox_provider,
    )

    result = await adapter(
        ExecutionContext(
            message=build_message(parts=[{"type": "text", "text": "hello"}]),
            environment={},
        )
    )

    assert result.status == "completed"
    assert len(sandbox_provider.calls) == 1
    assert sandbox_provider.sandbox.closed is True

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
    adapter = OpenAIAgentsAdapter(
        session_factory,
        sandbox_provider=sandbox_provider,
        default_timeout_seconds=300,
    )

    result = await adapter(
        ExecutionContext(
            message=build_message(parts=[{"type": "text", "text": "hello"}]),
            environment={},
        )
    )

    assert result.status == "failed"
    assert result.output == {
        "error": {
            "message": "Manifest runtime timeout exceeds the worker sandbox timeout."
        }
    }
    assert sandbox_provider.calls == []

    await engine.dispose()


@pytest.mark.asyncio
async def test_openai_agents_adapter_closes_sandbox_on_failed_command() -> None:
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
    adapter = OpenAIAgentsAdapter(
        session_factory,
        sandbox_provider=sandbox_provider,
    )

    result = await adapter(
        ExecutionContext(
            message=build_message(parts=[{"type": "text", "text": "hello"}]),
            environment={},
        )
    )

    assert result.status == "failed"
    assert sandbox_provider.sandbox.closed is True

    await engine.dispose()
