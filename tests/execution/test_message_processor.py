from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from agent_host.application import MessageProcessingResult
from agent_host.contracts import MessageResponse
from agent_host.db import Agent, Session, Version, metadata
from agent_host.domain import MessageStatus
from agent_host.execution import VersionedMessageProcessor


async def build_session_factory() -> tuple[
    async_sessionmaker[AsyncSession], AsyncEngine
]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    return async_sessionmaker(engine, expire_on_commit=False), engine


def build_message(message_id: str, session_id: str) -> MessageResponse:
    return MessageResponse(
        id=message_id,
        session_id=session_id,
        sequence_number=1,
        parts=[{"type": "text", "text": "hello"}],
        metadata=None,
        status=MessageStatus.QUEUED,
        attempt=1,
        output=None,
        created_at=datetime.now(UTC),
        completed_at=None,
    )


@pytest.mark.asyncio
async def test_versioned_message_processor_routes_to_manifest_sdk() -> None:
    session_factory, engine = await build_session_factory()
    calls: list[str] = []

    async def fake_processor(message: MessageResponse) -> MessageProcessingResult:
        calls.append(message.id)
        return MessageProcessingResult(
            status="completed",
            output={"parts": [{"type": "text", "text": "ok"}]},
        )

    processor = VersionedMessageProcessor(
        session_factory,
        adapter_factories={"custom-sdk": lambda _: fake_processor},
    )

    async with session_factory() as session:
        session.add(
            Agent(
                id="agt_123",
                name="support-agent",
                owner_principal_id="principal_123",
                active_version_id="ver_123",
            )
        )
        session.add(
            Version(
                id="ver_123",
                agent_id="agt_123",
                manifest_json={"sdk": "custom-sdk", "entrypoint": "agent.py:agent"},
                source_bundle_key="bundles/source.tar.gz",
            )
        )
        session.add(
            Session(
                id="sess_123",
                agent_id="agt_123",
                version_id="ver_123",
                last_message_id=None,
                last_message_status=None,
            )
        )
        await session.commit()

    result = await processor(build_message("msg_123", "sess_123"))

    assert calls == ["msg_123"]
    assert result.status == "completed"
    assert result.output == {"parts": [{"type": "text", "text": "ok"}]}

    await engine.dispose()


@pytest.mark.asyncio
async def test_versioned_message_processor_returns_failed_for_unknown_sdk() -> None:
    session_factory, engine = await build_session_factory()
    processor = VersionedMessageProcessor(session_factory)

    async with session_factory() as session:
        session.add(
            Agent(
                id="agt_456",
                name="support-agent",
                owner_principal_id="principal_123",
                active_version_id="ver_456",
            )
        )
        session.add(
            Version(
                id="ver_456",
                agent_id="agt_456",
                manifest_json={"sdk": "opencode", "entrypoint": "src/agent.ts:agent"},
                source_bundle_key="bundles/source.tar.gz",
            )
        )
        session.add(
            Session(
                id="sess_456",
                agent_id="agt_456",
                version_id="ver_456",
                last_message_id=None,
                last_message_status=None,
            )
        )
        await session.commit()

    result = await processor(build_message("msg_456", "sess_456"))

    assert result.status == "failed"
    assert result.output == {
        "error": {"message": "No sync processor is configured for sdk 'opencode'."}
    }

    await engine.dispose()
