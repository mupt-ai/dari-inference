from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

import agent_host.application.sessions as sessions_module
from agent_host.contracts import SESSION_LLM_API_KEY_OVERRIDE_SECRET_NAME
from agent_host.application.errors import (
    AgentAccessError,
    AgentNotFoundError,
    SessionAccessError,
    SessionNotFoundError,
    StorageBindingAccessError,
    StorageBindingNotFoundError,
    StorageBindingValidationError,
    UserInputError,
    VersionNotFoundError,
)
from agent_host.application.sessions import SessionService
from agent_host.db import (
    Agent,
    Message,
    Organization,
    OrganizationMembership,
    SessionEvent,
    SessionSecret,
    StorageBinding,
    User,
    Version,
    metadata,
)
from agent_host.domain import (
    MessageStatus,
    OrganizationRole,
    StorageBindingProvider,
)
from agent_host.execution import InsecureTestCredentialCipher


class FakeSession:
    def __init__(self, records: dict[tuple[object, str], object | None] | None = None):
        self.records = records or {}

    async def get(self, model: object, key: str, **kwargs: object) -> object | None:
        del kwargs
        return self.records.get((model, key))


class FakeCredentialResolver:
    async def resolve_one(
        self,
        organization_id: str,
        name: str,
        *,
        touch_last_used: bool = True,
    ) -> SimpleNamespace:
        del organization_id, name, touch_last_used
        return SimpleNamespace(
            value=(
                '{"client_email":"svc@example.test",'
                '"private_key":"key","type":"service_account"}'
            )
        )


def _service() -> SessionService:
    return SessionService(
        credential_resolver=FakeCredentialResolver(),
        credential_cipher=InsecureTestCredentialCipher(),
    )


async def _build_session_factory() -> tuple[
    AsyncEngine, async_sessionmaker[AsyncSession]
]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _manifest(*, storage_binding: str | None = "workspace") -> dict[str, object]:
    sandbox: dict[str, object] = {
        "provider": "e2b",
        "provider_api_key_secret": "E2B_API_KEY",
        "internet_access": True,
    }
    if storage_binding is not None:
        sandbox["storage_binding"] = storage_binding
    return {
        "name": "support-agent",
        "harness": "flue",
        "instructions": {"system": "instructions.md"},
        "llm": {
            "default": "compatible",
            "options": {
                "compatible": {
                    "model": "openai/gpt-5.5",
                    "base_url": "https://llm.example.test/v1",
                },
                "fireworks": {
                    "model": "deepseek-ai/DeepSeek-V4-Pro",
                    "provider": "fireworks",
                    "api_key_secret": "FIREWORKS_API_KEY",
                },
            },
        },
        "sandbox": sandbox,
        "built_in_tools": [{"name": "read", "execution_mode": "main"}],
        "custom_tools": [],
        "skills": [],
    }


async def _seed_session_service_org(session: AsyncSession) -> None:
    now = datetime.now(tz=UTC)
    user = User(
        id="usr_sessions",
        supabase_user_id="sup_sessions",
        email="sessions@example.test",
        display_name="Sessions Owner",
        created_at=now,
    )
    organization = Organization(
        id="org_sessions",
        name="Sessions Org",
        slug="sessions-org",
        created_by_user_id=user.id,
        created_at=now,
    )
    agent = Agent(
        id="agt_sessions",
        name="support-agent",
        organization_id=organization.id,
        active_version_id=None,
        created_at=now,
    )
    version = Version(
        id="ver_sessions",
        agent_id=agent.id,
        source_snapshot_id=None,
        manifest_json=_manifest(),
        source_bundle_key="source-bundles/ver_sessions.tar.gz",
        source_metadata=None,
        runtime_metadata_json={
            "agent_host": {"managed_resources": {"system_prompt": "You are helpful."}}
        },
        created_at=now,
    )
    binding = StorageBinding(
        id="sb_sessions",
        organization_id=organization.id,
        provider=StorageBindingProvider.GCS,
        name="workspace",
        bucket="dari-test-bucket",
        base_prefix="sessions",
        service_account_key_credential_name="GCS_SERVICE_ACCOUNT",
        created_by_user_id=user.id,
        updated_by_user_id=user.id,
        created_at=now,
        updated_at=now,
    )
    session.add_all(
        [
            user,
            organization,
            OrganizationMembership(
                organization_id=organization.id,
                user_id=user.id,
                role=OrganizationRole.OWNER,
                created_at=now,
            ),
            agent,
            version,
            binding,
        ]
    )
    await session.flush()
    agent.active_version_id = version.id
    await session.commit()


@pytest.mark.asyncio
async def test_create_session_rejects_missing_active_or_requested_version() -> None:
    service = _service()
    session = FakeSession()

    async def agent_without_active_version(*args: object, **kwargs: object):
        del args, kwargs
        return SimpleNamespace(id="agt_123", active_version_id=None)

    service.require_accessible_agent = agent_without_active_version  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="does not have an active version"):
        await service.create_session(
            session,  # type: ignore[arg-type]
            "agt_123",
            principal_id="org_123",
        )

    async def agent_with_missing_active_version(*args: object, **kwargs: object):
        del args, kwargs
        return SimpleNamespace(id="agt_123", active_version_id="ver_missing")

    service.require_accessible_agent = agent_with_missing_active_version  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="active version"):
        await service.create_session(
            session,  # type: ignore[arg-type]
            "agt_123",
            principal_id="org_123",
        )
    with pytest.raises(VersionNotFoundError):
        await service.create_session(
            session,  # type: ignore[arg-type]
            "agt_123",
            principal_id="org_123",
            version_id="ver_missing",
        )


@pytest.mark.asyncio
async def test_encrypt_runtime_secrets_validation_paths() -> None:
    service = _service()

    with pytest.raises(ValueError, match="reserved"):
        await service._encrypt_runtime_secrets({"_DARI_SESSION_LLM_API_KEY": "sk"})
    with pytest.raises(ValueError, match="Duplicate"):
        await service._encrypt_runtime_secrets({"TOKEN": "one", "TOKEN ": "two"})
    with pytest.raises(ValueError, match="non-empty"):
        await service._encrypt_runtime_secrets({"TOKEN": ""})
    with pytest.raises(ValueError, match="LLM API key"):
        await service._encrypt_runtime_secrets(None, llm_api_key="")


@pytest.mark.asyncio
async def test_session_detail_and_transcript_error_paths() -> None:
    service = _service()

    async def missing_agent_session(*args: object, **kwargs: object):
        del args, kwargs
        return SimpleNamespace(agent_id="agt_missing", id="sess_123")

    service.require_accessible_session = missing_agent_session  # type: ignore[method-assign]
    with pytest.raises(AgentNotFoundError):
        await service.get_session_transcript(
            FakeSession(),  # type: ignore[arg-type]
            "sess_123",
            principal_id="org_123",
        )

    async def accessible_agent(*args: object, **kwargs: object):
        del args, kwargs
        return SimpleNamespace(id="agt_123")

    async def mismatched_session(*args: object, **kwargs: object):
        del args, kwargs
        return SimpleNamespace(agent_id="agt_other", id="sess_123")

    service.require_accessible_agent = accessible_agent  # type: ignore[method-assign]
    service.require_accessible_session = mismatched_session  # type: ignore[method-assign]
    with pytest.raises(SessionNotFoundError):
        await service.get_agent_session_detail(
            FakeSession(),  # type: ignore[arg-type]
            "agt_123",
            "sess_123",
            principal_id="org_123",
        )


@pytest.mark.asyncio
async def test_storage_binding_resolution_error_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _service()
    session = FakeSession()
    unsupported_provider = SimpleNamespace(value="s3")

    assert (
        await service._require_accessible_storage_binding(
            session,  # type: ignore[arg-type]
            storage_binding_id=None,
            principal_id="org_123",
        )
        is None
    )

    async def validate_key(**kwargs: object) -> None:
        del kwargs

    monkeypatch.setattr(
        sessions_module,
        "validate_storage_binding_service_account_key_credential",
        validate_key,
    )

    async def lookup_deleted(*args: object, **kwargs: object) -> SimpleNamespace:
        del args, kwargs
        return SimpleNamespace(
            record=SimpleNamespace(
                deleted_at=datetime.now(tz=UTC),
                provider=StorageBindingProvider.GCS,
            ),
            exists=True,
        )

    monkeypatch.setattr(
        sessions_module,
        "lookup_storage_binding_for_principal",
        lookup_deleted,
    )
    with pytest.raises(StorageBindingNotFoundError):
        await service._require_accessible_storage_binding(
            session,  # type: ignore[arg-type]
            storage_binding_id="sb_123",
            principal_id="org_123",
        )

    async def lookup_unsupported(*args: object, **kwargs: object) -> SimpleNamespace:
        del args, kwargs
        return SimpleNamespace(
            record=SimpleNamespace(deleted_at=None, provider=unsupported_provider),
            exists=True,
        )

    monkeypatch.setattr(
        sessions_module,
        "lookup_storage_binding_for_principal",
        lookup_unsupported,
    )
    with pytest.raises(StorageBindingValidationError, match="s3"):
        await service._require_accessible_storage_binding(
            session,  # type: ignore[arg-type]
            storage_binding_id="sb_123",
            principal_id="org_123",
        )

    async def lookup_missing(*args: object, **kwargs: object) -> SimpleNamespace:
        del args, kwargs
        return SimpleNamespace(record=None, exists=False)

    monkeypatch.setattr(
        sessions_module,
        "lookup_storage_binding_for_principal",
        lookup_missing,
    )
    with pytest.raises(StorageBindingNotFoundError):
        await service._require_accessible_storage_binding(
            session,  # type: ignore[arg-type]
            storage_binding_id="sb_123",
            principal_id="org_123",
        )

    async def lookup_inaccessible(*args: object, **kwargs: object) -> SimpleNamespace:
        del args, kwargs
        return SimpleNamespace(record=None, exists=True)

    monkeypatch.setattr(
        sessions_module,
        "lookup_storage_binding_for_principal",
        lookup_inaccessible,
    )
    with pytest.raises(StorageBindingAccessError):
        await service._require_accessible_storage_binding(
            session,  # type: ignore[arg-type]
            storage_binding_id="sb_123",
            principal_id="org_123",
        )


@pytest.mark.asyncio
async def test_storage_binding_name_resolution_error_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _service()
    session = FakeSession()
    unsupported_provider = SimpleNamespace(value="s3")

    async def validate_key(**kwargs: object) -> None:
        del kwargs

    monkeypatch.setattr(
        sessions_module,
        "validate_storage_binding_service_account_key_credential",
        validate_key,
    )

    async def lookup_name_deleted(*args: object, **kwargs: object) -> SimpleNamespace:
        del args, kwargs
        return SimpleNamespace(
            record=SimpleNamespace(
                deleted_at=datetime.now(tz=UTC),
                provider=StorageBindingProvider.GCS,
            ),
            exists=True,
        )

    monkeypatch.setattr(
        sessions_module,
        "lookup_storage_binding_by_name_for_principal",
        lookup_name_deleted,
    )
    with pytest.raises(StorageBindingNotFoundError):
        await service._require_accessible_storage_binding_by_name(
            session,  # type: ignore[arg-type]
            storage_binding_name="Workspace",
            principal_id="org_123",
        )

    async def lookup_name_unsupported(
        *args: object,
        **kwargs: object,
    ) -> SimpleNamespace:
        del args, kwargs
        return SimpleNamespace(
            record=SimpleNamespace(deleted_at=None, provider=unsupported_provider),
            exists=True,
        )

    monkeypatch.setattr(
        sessions_module,
        "lookup_storage_binding_by_name_for_principal",
        lookup_name_unsupported,
    )
    with pytest.raises(StorageBindingValidationError, match="s3"):
        await service._require_accessible_storage_binding_by_name(
            session,  # type: ignore[arg-type]
            storage_binding_name="workspace",
            principal_id="org_123",
        )

    async def lookup_name_missing(*args: object, **kwargs: object) -> SimpleNamespace:
        del args, kwargs
        return SimpleNamespace(record=None, exists=False)

    monkeypatch.setattr(
        sessions_module,
        "lookup_storage_binding_by_name_for_principal",
        lookup_name_missing,
    )
    with pytest.raises(StorageBindingNotFoundError):
        await service._require_accessible_storage_binding_by_name(
            session,  # type: ignore[arg-type]
            storage_binding_name="workspace",
            principal_id="org_123",
        )

    async def lookup_name_inaccessible(
        *args: object,
        **kwargs: object,
    ) -> SimpleNamespace:
        del args, kwargs
        return SimpleNamespace(record=None, exists=True)

    monkeypatch.setattr(
        sessions_module,
        "lookup_storage_binding_by_name_for_principal",
        lookup_name_inaccessible,
    )
    with pytest.raises(StorageBindingAccessError):
        await service._require_accessible_storage_binding_by_name(
            session,  # type: ignore[arg-type]
            storage_binding_name="workspace",
            principal_id="org_123",
        )


@pytest.mark.asyncio
async def test_resolve_session_storage_binding_rejects_missing_active_version() -> None:
    service = _service()
    agent = SimpleNamespace(id="agt_123", active_version_id="ver_missing")

    with pytest.raises(RuntimeError, match="active version"):
        await service._resolve_session_storage_binding(
            FakeSession(),  # type: ignore[arg-type]
            agent=agent,
            explicit_storage_binding_id=None,
            principal_id="org_123",
        )


def test_timeline_empty_text_block_other_types_are_not_empty() -> None:
    assert sessions_module._is_empty_assistant_content_block({"type": "image"}) is False


@pytest.mark.asyncio
async def test_create_session_and_read_models_success_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _service()
    captured_events: list[tuple[tuple[object, ...], dict[str, object]]] = []

    async def capture_event(
        *args: object,
        **kwargs: object,
    ) -> None:
        captured_events.append((args, kwargs))

    monkeypatch.setattr(sessions_module, "capture_event", capture_event)
    engine, session_factory = await _build_session_factory()
    try:
        async with session_factory() as db_session:
            await _seed_session_service_org(db_session)
            created = await service.create_session(
                db_session,
                "agt_sessions",
                principal_id="org_sessions",
                user_id="usr_sessions",
                name="first run",
                runtime_secrets={"TOKEN": "runtime-secret"},
                llm_id="compatible",
                llm_api_key="sk-test",
                metadata={"environment": "dev"},
            )

            assert created.name == "first run"
            assert created.storage_binding_id == "sb_sessions"
            assert created.llm_id == "compatible"
            assert created.internet_access is True
            assert created.metadata == {"environment": "dev"}
            assert captured_events[0][0] == ("session.created",)
            assert captured_events[0][1]["distinct_id"] == "usr_sessions"

            secrets = list(
                (
                    await db_session.scalars(
                        select(SessionSecret)
                        .where(SessionSecret.session_id == created.id)
                        .order_by(SessionSecret.name)
                    )
                ).all()
            )
            assert {secret.name for secret in secrets} == {
                SESSION_LLM_API_KEY_OVERRIDE_SECRET_NAME,
                "TOKEN",
            }

            now = datetime.now(tz=UTC)
            db_session.add(
                Message(
                    id="msg_sessions",
                    session_id=created.id,
                    sequence_number=1,
                    parts=[{"type": "text", "text": "hello"}],
                    message_metadata=None,
                    status=MessageStatus.COMPLETED.value,
                    attempt=1,
                    output={"content": [{"type": "text", "text": "done"}]},
                    created_at=now,
                    completed_at=now,
                )
            )
            db_session.add_all(
                [
                    SessionEvent(
                        id="evt_user",
                        session_id=created.id,
                        sequence_number=1,
                        message_id="msg_sessions",
                        event_type="user.message",
                        source="user",
                        actor_type="user",
                        actor_id="usr_sessions",
                        dedup_key=None,
                        data={"content": [{"type": "text", "text": "hello"}]},
                        created_at=now,
                    ),
                    SessionEvent(
                        id="evt_tool",
                        session_id=created.id,
                        sequence_number=2,
                        message_id="msg_sessions",
                        event_type="tool.result_submitted",
                        source="flue",
                        actor_type="tool",
                        actor_id=None,
                        dedup_key=None,
                        data={
                            "toolCallId": "call_1",
                            "toolName": "read",
                            "input": {"path": "README.md"},
                            "result": [{"type": "text", "text": "ok"}],
                        },
                        created_at=now,
                    ),
                    SessionEvent(
                        id="evt_assistant",
                        session_id=created.id,
                        sequence_number=3,
                        message_id="msg_sessions",
                        event_type="assistant.message_completed",
                        source="flue",
                        actor_type="assistant",
                        actor_id=None,
                        dedup_key=None,
                        data={"content": [{"type": "text", "text": "done"}]},
                        created_at=now,
                    ),
                ]
            )
            await db_session.commit()

            agent_sessions = await service.list_agent_sessions(
                db_session,
                "agt_sessions",
                principal_id="org_sessions",
            )
            assert agent_sessions.agent.id == "agt_sessions"
            assert agent_sessions.sessions[0].message_count == 1
            assert agent_sessions.sessions[0].last_message_created_at is not None

            listed = await service.list_sessions(
                db_session,
                principal_id="org_sessions",
                metadata_filters={"environment": "dev"},
            )
            assert [item.id for item in listed] == [created.id]
            fetched = await service.get_session(
                db_session,
                created.id,
                principal_id="org_sessions",
            )
            assert fetched.id == created.id

            transcript = await service.get_session_transcript(
                db_session,
                created.id,
                principal_id="org_sessions",
            )
            assert transcript.agent.id == "agt_sessions"
            assert [item.type for item in transcript.timeline.items] == [
                "user_message",
                "tool_call",
                "assistant_message",
            ]

            detail = await service.get_agent_session_detail(
                db_session,
                "agt_sessions",
                created.id,
                principal_id="org_sessions",
            )
            assert detail.system_prompt == "You are helpful."
            assert detail.cost_summary.total_cost_usd == 0
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_session_access_helpers_and_validation_edges(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _service()

    async def lookup_missing_agent(*args: object, **kwargs: object) -> SimpleNamespace:
        del args, kwargs
        return SimpleNamespace(record=None, exists=False)

    monkeypatch.setattr(
        sessions_module,
        "lookup_agent_for_principal",
        lookup_missing_agent,
    )
    with pytest.raises(AgentNotFoundError):
        await service.require_accessible_agent(
            FakeSession(),  # type: ignore[arg-type]
            "agt_missing",
            principal_id="org_sessions",
        )

    async def lookup_inaccessible_agent(
        *args: object,
        **kwargs: object,
    ) -> SimpleNamespace:
        del args, kwargs
        return SimpleNamespace(record=None, exists=True)

    monkeypatch.setattr(
        sessions_module,
        "lookup_agent_for_principal",
        lookup_inaccessible_agent,
    )
    with pytest.raises(AgentAccessError):
        await service.require_accessible_agent(
            FakeSession(),  # type: ignore[arg-type]
            "agt_other",
            principal_id="org_sessions",
        )

    async def lookup_missing_session(
        *args: object,
        **kwargs: object,
    ) -> SimpleNamespace:
        del args, kwargs
        return SimpleNamespace(record=None, exists=False)

    monkeypatch.setattr(
        sessions_module,
        "lookup_session_for_principal",
        lookup_missing_session,
    )
    with pytest.raises(SessionNotFoundError):
        await service.require_accessible_session(
            FakeSession(),  # type: ignore[arg-type]
            "sess_missing",
            principal_id="org_sessions",
        )

    async def lookup_inaccessible_session(
        *args: object,
        **kwargs: object,
    ) -> SimpleNamespace:
        del args, kwargs
        return SimpleNamespace(record=None, exists=True)

    monkeypatch.setattr(
        sessions_module,
        "lookup_session_for_principal",
        lookup_inaccessible_session,
    )
    with pytest.raises(SessionAccessError):
        await service.require_accessible_session(
            FakeSession(),  # type: ignore[arg-type]
            "sess_other",
            principal_id="org_sessions",
        )

    with pytest.raises(UserInputError, match="requires llm_api_key"):
        sessions_module._resolve_session_llm_id(
            _manifest(),
            None,
            llm_api_key=None,
        )
    assert (
        sessions_module._resolve_session_llm_id(
            _manifest(),
            None,
            llm_api_key=None,
            runtime_metadata={
                "agent_host": {
                    "model_backend": {"kind": "router", "router_id": "rtr_123"}
                }
            },
        )
        == "compatible"
    )
    with pytest.raises(UserInputError, match="Unknown llm_id"):
        sessions_module._resolve_session_llm_id(
            _manifest(),
            "missing",
            llm_api_key="sk-test",
        )
    with pytest.raises(UserInputError, match="kind must be 'direct' or 'router'"):
        sessions_module._resolve_session_llm_id(
            _manifest(),
            None,
            llm_api_key=None,
            runtime_metadata={"agent_host": {"model_backend": {"kind": "unknown"}}},
        )
    assert sessions_module._manifest_internet_access(_manifest()) is True

    with pytest.raises(RuntimeError, match="missing created_at"):
        service._build_response(
            SimpleNamespace(id="sess_missing_time", created_at=None)
        )
    with pytest.raises(RuntimeError, match="missing created_at"):
        service._build_agent_response(
            SimpleNamespace(id="agt_missing_time", created_at=None)
        )
    with pytest.raises(RuntimeError, match="non-null UTC"):
        sessions_module._require_utc(None)
    with pytest.raises(RuntimeError, match="missing created_at"):
        sessions_module._build_session_timeline(
            [
                SimpleNamespace(
                    id="evt_missing_time",
                    created_at=None,
                    event_type="user.message",
                    data={},
                    message_id=None,
                )
            ]
        )
