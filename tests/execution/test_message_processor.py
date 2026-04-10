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
from agent_host.db import (
    Agent,
    Organization,
    OrganizationCredential,
    OrganizationMembership,
    Session,
    User,
    Version,
    metadata,
)
from agent_host.domain import MessageStatus, OrganizationRole
from agent_host.execution import (
    ExecutionContext,
    InsecureTestCredentialCipher,
    SessionRuntimeEnvironmentResolver,
    VersionedMessageProcessor,
)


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
    environments: list[dict[str, str]] = []

    async def fake_processor(context: ExecutionContext) -> MessageProcessingResult:
        calls.append(context.message.id)
        environments.append(dict(context.environment))
        return MessageProcessingResult(
            status="completed",
            output={"parts": [{"type": "text", "text": "ok"}]},
        )

    processor = VersionedMessageProcessor(
        session_factory,
        adapter_factories={"custom-sdk": lambda _: fake_processor},
        runtime_environment_resolver=SessionRuntimeEnvironmentResolver(
            session_factory,
            cipher=InsecureTestCredentialCipher(),
        ),
    )

    async with session_factory() as session:
        session.add(
            User(
                id="usr_123",
                supabase_user_id="sup_123",
                email="owner@example.test",
                display_name="Owner",
            )
        )
        session.add(
            Organization(
                id="org_123",
                name="Support",
                slug="support",
                created_by_user_id="usr_123",
            )
        )
        session.add(
            OrganizationMembership(
                organization_id="org_123",
                user_id="usr_123",
                role=OrganizationRole.OWNER,
            )
        )
        session.add(
            OrganizationCredential(
                id="cred_123",
                organization_id="org_123",
                name="OPENAI_API_KEY",
                ciphertext=await InsecureTestCredentialCipher().encrypt("sk-test"),
                kms_key_name=InsecureTestCredentialCipher().key_name,
                value_fingerprint="fp",
                created_by_user_id="usr_123",
                updated_by_user_id="usr_123",
            )
        )
        session.add(
            Agent(
                id="agt_123",
                name="support-agent",
                organization_id="org_123",
                active_version_id="ver_123",
            )
        )
        session.add(
            Version(
                id="ver_123",
                agent_id="agt_123",
                manifest_json={
                    "sdk": "custom-sdk",
                    "entrypoint": "agent.py:agent",
                    "env": {"APP_ENV": "test"},
                    "secrets": ["OPENAI_API_KEY"],
                },
                source_bundle_key="bundles/source.tar.gz",
            )
        )
        session.add(
            Session(
                id="sess_123",
                organization_id="org_123",
                agent_id="agt_123",
                version_id="ver_123",
                last_message_id=None,
                last_message_status=None,
            )
        )
        await session.commit()

    result = await processor(build_message("msg_123", "sess_123"))

    assert calls == ["msg_123"]
    assert environments == [{"APP_ENV": "test", "OPENAI_API_KEY": "sk-test"}]
    assert result.status == "completed"
    assert result.output == {"parts": [{"type": "text", "text": "ok"}]}

    await engine.dispose()


@pytest.mark.asyncio
async def test_versioned_message_processor_preserves_legacy_lowercase_env_keys() -> (
    None
):
    session_factory, engine = await build_session_factory()
    environments: list[dict[str, str]] = []

    async def fake_processor(context: ExecutionContext) -> MessageProcessingResult:
        environments.append(dict(context.environment))
        return MessageProcessingResult(
            status="completed",
            output={"parts": [{"type": "text", "text": "ok"}]},
        )

    processor = VersionedMessageProcessor(
        session_factory,
        adapter_factories={"custom-sdk": lambda _: fake_processor},
        runtime_environment_resolver=SessionRuntimeEnvironmentResolver(
            session_factory,
            cipher=InsecureTestCredentialCipher(),
        ),
    )

    async with session_factory() as session:
        session.add(
            User(
                id="usr_legacy",
                supabase_user_id="sup_legacy",
                email="legacy@example.test",
                display_name="Legacy",
            )
        )
        session.add(
            Organization(
                id="org_legacy",
                name="Legacy Support",
                slug="legacy-support",
                created_by_user_id="usr_legacy",
            )
        )
        session.add(
            OrganizationMembership(
                organization_id="org_legacy",
                user_id="usr_legacy",
                role=OrganizationRole.OWNER,
            )
        )
        session.add(
            Agent(
                id="agt_legacy",
                name="support-agent",
                organization_id="org_legacy",
                active_version_id="ver_legacy",
            )
        )
        session.add(
            Version(
                id="ver_legacy",
                agent_id="agt_legacy",
                manifest_json={
                    "sdk": "custom-sdk",
                    "entrypoint": "agent.py:agent",
                    "env": {"app_env": "test"},
                },
                source_bundle_key="bundles/source.tar.gz",
            )
        )
        session.add(
            Session(
                id="sess_legacy",
                organization_id="org_legacy",
                agent_id="agt_legacy",
                version_id="ver_legacy",
                last_message_id=None,
                last_message_status=None,
            )
        )
        await session.commit()

    result = await processor(build_message("msg_legacy", "sess_legacy"))

    assert result.status == "completed"
    assert environments == [{"app_env": "test"}]

    await engine.dispose()


@pytest.mark.asyncio
async def test_versioned_message_processor_returns_failed_for_unknown_sdk() -> None:
    session_factory, engine = await build_session_factory()
    processor = VersionedMessageProcessor(session_factory, adapter_factories={})

    async with session_factory() as session:
        session.add(
            User(
                id="usr_456",
                supabase_user_id="sup_456",
                email="owner2@example.test",
                display_name="Owner 2",
            )
        )
        session.add(
            Organization(
                id="org_456",
                name="Support 2",
                slug="support-2",
                created_by_user_id="usr_456",
            )
        )
        session.add(
            OrganizationMembership(
                organization_id="org_456",
                user_id="usr_456",
                role=OrganizationRole.OWNER,
            )
        )
        session.add(
            Agent(
                id="agt_456",
                name="support-agent",
                organization_id="org_456",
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
                organization_id="org_456",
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


@pytest.mark.asyncio
async def test_versioned_message_processor_fails_when_declared_credential_is_missing() -> (
    None
):
    session_factory, engine = await build_session_factory()
    processor = VersionedMessageProcessor(
        session_factory,
        adapter_factories={"custom-sdk": lambda _: pytest.fail("adapter not reached")},
        runtime_environment_resolver=SessionRuntimeEnvironmentResolver(
            session_factory,
            cipher=InsecureTestCredentialCipher(),
        ),
    )

    async with session_factory() as session:
        session.add(
            User(
                id="usr_missing",
                supabase_user_id="sup_missing",
                email="missing@example.test",
                display_name="Missing",
            )
        )
        session.add(
            Organization(
                id="org_missing",
                name="Support Missing",
                slug="support-missing",
                created_by_user_id="usr_missing",
            )
        )
        session.add(
            OrganizationMembership(
                organization_id="org_missing",
                user_id="usr_missing",
                role=OrganizationRole.OWNER,
            )
        )
        session.add(
            Agent(
                id="agt_missing",
                name="support-agent",
                organization_id="org_missing",
                active_version_id="ver_missing",
            )
        )
        session.add(
            Version(
                id="ver_missing",
                agent_id="agt_missing",
                manifest_json={
                    "sdk": "custom-sdk",
                    "entrypoint": "agent.py:agent",
                    "secrets": ["OPENAI_API_KEY"],
                },
                source_bundle_key="bundles/source.tar.gz",
            )
        )
        session.add(
            Session(
                id="sess_missing",
                organization_id="org_missing",
                agent_id="agt_missing",
                version_id="ver_missing",
                last_message_id=None,
                last_message_status=None,
            )
        )
        await session.commit()

    result = await processor(build_message("msg_missing", "sess_missing"))

    assert result.status == "failed"
    assert result.output == {
        "error": {
            "message": ("Missing credentials for this organization: OPENAI_API_KEY")
        }
    }

    await engine.dispose()
