from __future__ import annotations

import hashlib
import io
import tarfile
from typing import Any

import pytest
import yaml
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from agent_host.application import (
    AgentNameAmbiguousError,
    AgentPublishingService,
    InlineAgentPublishingService,
    ManifestValidationError,
    PreparedRuntimeBuildError,
    PreparedRuntimeBuildPlatformError as ApplicationPreparedRuntimeBuildPlatformError,
    SourceSnapshotInUseError,
    SourceSnapshotService,
)
from agent_host.application.publishing import (
    PUBLISH_LEASE_DURATION,
    _merge_manifest_agents_md,
    _merge_manifest_tool_profile,
)
from agent_host.contracts import (
    AgentManifest,
    CreateAgentRequest,
    CreateInlineAgentRequest,
    InlineSourceBundle,
    PublishAgentVersionRequest,
    PublishInlineAgentVersionRequest,
)
from agent_host.db import (
    Agent,
    OrganizationCredential,
    SourceSnapshot,
    Version,
    metadata,
)
from agent_host.domain import (
    ArchiveFormat,
    ExecutionBackendProvider,
    SourceSnapshotOrigin,
    SourceSnapshotStatus,
)
from agent_host.execution import (
    InMemorySourceSnapshotObjectStore,
    InsecureTestCredentialCipher,
    InMemoryPreparedRuntimeBuilder,
    OrganizationCredentialResolver,
    PreparedRuntimeBuildFailure,
    PreparedRuntimeBuildRequest,
    PreparedRuntimeBuildResult,
    PreparedRuntimeBuildPlatformError,
    PreparedRuntimeBuilder,
)


DEFAULT_ORG_ID = "org_principal_123"
E2B_CREDENTIAL_NAME = "E2B_API_KEY"
E2B_CREDENTIAL_VALUE = "e2b-secret"
OPENROUTER_CREDENTIAL_NAME = "OPENROUTER_API_KEY"
OPENROUTER_CREDENTIAL_VALUE = "openrouter-secret"


async def build_session() -> tuple[
    AsyncSession, AsyncEngine, InMemorySourceSnapshotObjectStore
]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    session = session_factory()
    await seed_organization_credential(
        session,
        organization_id=DEFAULT_ORG_ID,
        name=E2B_CREDENTIAL_NAME,
        value=E2B_CREDENTIAL_VALUE,
    )
    await _seed_credential(
        session,
        name=OPENROUTER_CREDENTIAL_NAME,
        value=OPENROUTER_CREDENTIAL_VALUE,
    )
    await session.commit()
    object_store = InMemorySourceSnapshotObjectStore()
    return session, engine, object_store


async def seed_organization_credential(
    session: AsyncSession,
    *,
    organization_id: str,
    name: str,
    value: str,
) -> None:
    from agent_host.db import User, Organization

    cipher = InsecureTestCredentialCipher()
    ciphertext = await cipher.encrypt(value)
    user = User(
        id=f"usr_{organization_id}",
        supabase_user_id=f"sup_{organization_id}",
        email=f"{organization_id}@example.test",
        display_name="Test User",
    )
    organization = Organization(
        id=organization_id,
        name="Test Org",
        slug=f"test-{organization_id}",
        created_by_user_id=user.id,
        personal_owner_user_id=None,
    )
    session.add_all([user, organization])
    await session.flush()
    session.add(
        OrganizationCredential(
            id=f"cred_{organization_id}_{name}",
            organization_id=organization_id,
            name=name,
            ciphertext=ciphertext,
            kms_key_name="test-kms-key",
            value_fingerprint=hashlib.sha256(value.encode()).hexdigest(),
            created_by_user_id=user.id,
            updated_by_user_id=user.id,
        )
    )


async def _seed_credential(
    session: AsyncSession,
    *,
    name: str,
    value: str,
    organization_id: str = DEFAULT_ORG_ID,
) -> None:
    cipher = InsecureTestCredentialCipher()
    ciphertext = await cipher.encrypt(value)
    session.add(
        OrganizationCredential(
            id=f"cred_{organization_id}_{name}",
            organization_id=organization_id,
            name=name,
            ciphertext=ciphertext,
            kms_key_name="test-kms-key",
            value_fingerprint=hashlib.sha256(value.encode()).hexdigest(),
            created_by_user_id=f"usr_{organization_id}",
            updated_by_user_id=f"usr_{organization_id}",
        )
    )


def _build_bundle_archive_bytes(
    manifest_yaml: bytes,
    dockerfile: bytes,
    *,
    extra_files: dict[str, bytes] | None = None,
) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        files = {
            "dari.yml": manifest_yaml,
            "Dockerfile": dockerfile,
            "prompts/system.md": b"Hello.\n",
        }
        if extra_files is not None:
            files.update(extra_files)
        for name, contents in files.items():
            info = tarfile.TarInfo(name=name)
            info.size = len(contents)
            archive.addfile(info, io.BytesIO(contents))
    return buffer.getvalue()


def _manifest_yaml(**overrides: Any) -> bytes:
    """Render a default publish-path manifest with optional per-test overrides.

    Overrides replace top-level keys; pass ``sandbox={...}`` to swap the
    sandbox block entirely. Returns UTF-8 YAML bytes ready for bundling.
    """
    payload: dict[str, Any] = {
        "name": "support-agent",
        "harness": "pi",
        "instructions": {"system": "prompts/system.md"},
        "llm": {
            "model": "openai/gpt-5.5",
            "api_key_secret": OPENROUTER_CREDENTIAL_NAME,
        },
        "sandbox": {
            "provider": "e2b",
            "provider_api_key_secret": "E2B_API_KEY",
            "dockerfile": "Dockerfile",
        },
    }
    payload.update(overrides)
    return yaml.safe_dump(payload, sort_keys=False).encode("utf-8")


MANIFEST_YAML = _manifest_yaml()


async def _ingest_snapshot(
    session: AsyncSession,
    *,
    object_store: InMemorySourceSnapshotObjectStore,
    archive_bytes: bytes,
    snapshot_id: str = "src_123",
    organization_id: str = DEFAULT_ORG_ID,
) -> SourceSnapshot:
    from datetime import UTC, datetime

    from agent_host.domain import StorageProvider

    source_bundle_key = f"source-snapshots/{snapshot_id}/source.tar.gz"
    await object_store.write_object(
        bucket="source-bucket",
        object_key=source_bundle_key,
        content_type="application/gzip",
        payload=archive_bytes,
    )
    snapshot = SourceSnapshot(
        id=snapshot_id,
        organization_id=organization_id,
        status=SourceSnapshotStatus.READY,
        storage_provider=StorageProvider.GCS,
        bucket="source-bucket",
        object_key=source_bundle_key,
        archive_format=ArchiveFormat.TAR_GZ,
        size_bytes=len(archive_bytes),
        archive_sha256=hashlib.sha256(archive_bytes).hexdigest(),
        origin=SourceSnapshotOrigin.LOCAL_CLI,
        metadata_json=None,
        created_by_api_key_id=None,
        uploaded_at=datetime.now(tz=UTC),
        verified_at=datetime.now(tz=UTC),
    )
    session.add(snapshot)
    await session.flush()
    return snapshot


def _build_manifest() -> AgentManifest:
    return AgentManifest.from_object(
        {
            "name": "support-agent",
            "harness": "pi",
            "instructions": {"system": "prompts/system.md"},
            "llm": {"model": "openai/gpt-5.5"},
            "sandbox": {
                "provider": "e2b",
                "provider_api_key_secret": "E2B_API_KEY",
                "dockerfile": "Dockerfile",
            },
            "built_in_tools": [],
            "custom_tools": [],
        }
    )


def _build_publishing_service(
    session: AsyncSession,
    object_store: InMemorySourceSnapshotObjectStore,
    *,
    prepared_runtime_builder: PreparedRuntimeBuilder | None = None,
) -> AgentPublishingService:
    resolver = OrganizationCredentialResolver(
        lambda: session,
        cipher=InsecureTestCredentialCipher(),
    )
    return AgentPublishingService(
        object_store=object_store,
        organization_credential_resolver=resolver,
        prepared_runtime_builder=prepared_runtime_builder
        or InMemoryPreparedRuntimeBuilder(),
    )


class _SessionFactoryShim:
    """Adapter so OrganizationCredentialResolver can reuse one session."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def __call__(self) -> "_SessionFactoryContext":
        return _SessionFactoryContext(self._session)


class _SessionFactoryContext:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def __aenter__(self) -> AsyncSession:
        return self._session

    async def __aexit__(self, exc_type, exc, tb) -> None:  # noqa: ANN001
        return None


class _CapturingPreparedRuntimeBuilder:
    """In-memory prepared runtime builder that retains the last build request."""

    def __init__(self) -> None:
        self._delegate = InMemoryPreparedRuntimeBuilder()
        self.requests: list[PreparedRuntimeBuildRequest] = []

    async def build_prepared_runtime(
        self,
        request: PreparedRuntimeBuildRequest,
    ) -> PreparedRuntimeBuildResult:
        self.requests.append(request)
        return await self._delegate.build_prepared_runtime(request)

    async def delete_prepared_runtime(self, request) -> None:  # type: ignore[no-untyped-def]
        await self._delegate.delete_prepared_runtime(request)


@pytest.mark.asyncio
async def test_create_agent_plumbs_sandbox_resources_into_build_request() -> None:
    manifest_yaml = _manifest_yaml(
        sandbox={
            "provider": "e2b",
            "provider_api_key_secret": "E2B_API_KEY",
            "dockerfile": "Dockerfile",
            "resources": {"cpu": 4, "memory_mb": 8192},
        }
    )
    session, engine, object_store = await build_session()
    try:
        archive_bytes = _build_bundle_archive_bytes(manifest_yaml, b"FROM alpine\n")
        snapshot = await _ingest_snapshot(
            session, object_store=object_store, archive_bytes=archive_bytes
        )
        await session.commit()

        resolver = OrganizationCredentialResolver(
            _SessionFactoryShim(session),
            cipher=InsecureTestCredentialCipher(),
        )
        builder = _CapturingPreparedRuntimeBuilder()
        service = AgentPublishingService(
            object_store=object_store,
            organization_credential_resolver=resolver,
            prepared_runtime_builder=builder,
        )

        await service.create_agent(
            session,
            CreateAgentRequest(
                name="support-agent",
                source_snapshot_id=snapshot.id,
                runtime_metadata=None,
            ),
            principal_id=DEFAULT_ORG_ID,
        )

        assert len(builder.requests) == 1
        request = builder.requests[0]
        assert request.cpu_count == 4
        assert request.memory_mb == 8192
        assert request.dockerfile_path == "Dockerfile"
        assert request.provider is ExecutionBackendProvider.E2B
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_create_agent_publishes_version_with_manifest_sandbox() -> None:
    session, engine, object_store = await build_session()
    try:
        archive_bytes = _build_bundle_archive_bytes(MANIFEST_YAML, b"FROM alpine\n")
        snapshot = await _ingest_snapshot(
            session, object_store=object_store, archive_bytes=archive_bytes
        )
        await session.commit()

        resolver = OrganizationCredentialResolver(
            _SessionFactoryShim(session),
            cipher=InsecureTestCredentialCipher(),
        )
        builder = InMemoryPreparedRuntimeBuilder()
        service = AgentPublishingService(
            object_store=object_store,
            organization_credential_resolver=resolver,
            prepared_runtime_builder=builder,
        )

        result = await service.create_agent(
            session,
            CreateAgentRequest(
                name="support-agent",
                source_snapshot_id=snapshot.id,
                runtime_metadata=None,
            ),
            principal_id=DEFAULT_ORG_ID,
        )

        version = await session.get(Version, result.version_id)
        assert version is not None
        assert version.agent.organization_id == DEFAULT_ORG_ID
        assert version.agent.active_version_id == result.version_id
        prepared = version.runtime_metadata_json.get("agent_host", {}).get(
            "manifest_sandbox_prepared_runtime"
        )
        assert (
            prepared
            == {
                "provider": "e2b",
                "template_id": "tpl_ver_manifest-e2b".replace(
                    "ver_", f"{result.version_id}_"
                ),
            }
            or prepared["provider"] == "e2b"
        )
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_create_agent_attributes_events_to_user_and_org(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Publish events must use the user as distinct_id and the org as the group."""
    session, engine, object_store = await build_session()
    try:
        archive_bytes = _build_bundle_archive_bytes(MANIFEST_YAML, b"FROM alpine\n")
        snapshot = await _ingest_snapshot(
            session, object_store=object_store, archive_bytes=archive_bytes
        )
        await session.commit()

        events: list[dict] = []

        async def _record_event(event: str, **kwargs) -> None:
            events.append({"event": event, **kwargs})

        from agent_host.application import publishing as publishing_module

        monkeypatch.setattr(publishing_module, "capture_event", _record_event)

        resolver = OrganizationCredentialResolver(
            _SessionFactoryShim(session),
            cipher=InsecureTestCredentialCipher(),
        )
        service = AgentPublishingService(
            object_store=object_store,
            organization_credential_resolver=resolver,
            prepared_runtime_builder=InMemoryPreparedRuntimeBuilder(),
        )

        await service.create_agent(
            session,
            CreateAgentRequest(
                name="support-agent",
                source_snapshot_id=snapshot.id,
                runtime_metadata=None,
            ),
            principal_id=DEFAULT_ORG_ID,
            user_id="usr_publisher",
        )

        emitted = {e["event"] for e in events}
        assert {
            "publish.started",
            "publish.manifest_parsed",
            "publish.runtime_metadata_finalized",
            "publish.completed",
        } <= emitted

        for event in events:
            assert event["distinct_id"] == "usr_publisher", event
            assert event["organization_id"] == DEFAULT_ORG_ID, event
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_create_agent_falls_back_to_principal_without_user_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without a user_id the emitter falls back to the org (legacy behaviour)."""
    session, engine, object_store = await build_session()
    try:
        archive_bytes = _build_bundle_archive_bytes(MANIFEST_YAML, b"FROM alpine\n")
        snapshot = await _ingest_snapshot(
            session, object_store=object_store, archive_bytes=archive_bytes
        )
        await session.commit()

        events: list[dict] = []

        async def _record_event(event: str, **kwargs) -> None:
            events.append({"event": event, **kwargs})

        from agent_host.application import publishing as publishing_module

        monkeypatch.setattr(publishing_module, "capture_event", _record_event)

        resolver = OrganizationCredentialResolver(
            _SessionFactoryShim(session),
            cipher=InsecureTestCredentialCipher(),
        )
        service = AgentPublishingService(
            object_store=object_store,
            organization_credential_resolver=resolver,
            prepared_runtime_builder=InMemoryPreparedRuntimeBuilder(),
        )

        await service.create_agent(
            session,
            CreateAgentRequest(
                name="support-agent",
                source_snapshot_id=snapshot.id,
                runtime_metadata=None,
            ),
            principal_id=DEFAULT_ORG_ID,
        )

        assert events
        for event in events:
            assert event["distinct_id"] == DEFAULT_ORG_ID
            assert event["organization_id"] == DEFAULT_ORG_ID
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_agent_manifest_rejects_missing_llm() -> None:
    with pytest.raises(ValueError):
        AgentManifest.from_object(
            {
                "name": "support-agent",
                "harness": "pi",
                "instructions": {"system": "prompts/system.md"},
                "built_in_tools": [],
                "custom_tools": [],
            }
        )


_MANIFEST_WITH_LLM_YAML = _manifest_yaml(
    llm={
        "model": "gpt-4o",
        "base_url": "https://api.openai.com/v1",
        "api_key_secret": "OPENAI_API_KEY",
    },
)


_MANIFEST_WITH_SECRETS_YAML = _manifest_yaml(
    sandbox={
        "provider": "e2b",
        "provider_api_key_secret": "E2B_API_KEY",
        "dockerfile": "Dockerfile",
        "secrets": ["CUSTOM_TOOL_TOKEN"],
    },
)


@pytest.mark.asyncio
async def test_create_agent_rejects_missing_llm_api_key_secret() -> None:
    session, engine, object_store = await build_session()
    try:
        archive_bytes = _build_bundle_archive_bytes(
            _MANIFEST_WITH_LLM_YAML, b"FROM alpine\n"
        )
        snapshot = await _ingest_snapshot(
            session, object_store=object_store, archive_bytes=archive_bytes
        )
        await session.commit()

        service = _build_publishing_service(session, object_store)

        with pytest.raises(ManifestValidationError) as excinfo:
            await service.create_agent(
                session,
                CreateAgentRequest(
                    name="support-agent",
                    source_snapshot_id=snapshot.id,
                ),
                principal_id=DEFAULT_ORG_ID,
            )
        assert "OPENAI_API_KEY" in str(excinfo.value)
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_create_agent_rejects_missing_sandbox_provider_api_key_secret() -> None:
    session, engine, object_store = await build_session()
    try:
        archive_bytes = _build_bundle_archive_bytes(
            _manifest_yaml(
                sandbox={
                    "provider": "e2b",
                    "provider_api_key_secret": "MISSING_E2B_API_KEY",
                    "dockerfile": "Dockerfile",
                }
            ),
            b"FROM alpine\n",
        )
        snapshot = await _ingest_snapshot(
            session, object_store=object_store, archive_bytes=archive_bytes
        )
        await session.commit()

        service = _build_publishing_service(session, object_store)

        with pytest.raises(ManifestValidationError) as excinfo:
            await service.create_agent(
                session,
                CreateAgentRequest(
                    name="support-agent",
                    source_snapshot_id=snapshot.id,
                ),
                principal_id=DEFAULT_ORG_ID,
            )
        assert "MISSING_E2B_API_KEY" in str(excinfo.value)
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_create_agent_rejects_missing_manifest_secret() -> None:
    session, engine, object_store = await build_session()
    try:
        archive_bytes = _build_bundle_archive_bytes(
            _MANIFEST_WITH_SECRETS_YAML, b"FROM alpine\n"
        )
        snapshot = await _ingest_snapshot(
            session, object_store=object_store, archive_bytes=archive_bytes
        )
        await session.commit()

        service = _build_publishing_service(session, object_store)

        with pytest.raises(ManifestValidationError) as excinfo:
            await service.create_agent(
                session,
                CreateAgentRequest(
                    name="support-agent",
                    source_snapshot_id=snapshot.id,
                ),
                principal_id=DEFAULT_ORG_ID,
            )
        assert "CUSTOM_TOOL_TOKEN" in str(excinfo.value)
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_create_agent_accepts_manifest_when_llm_and_secrets_are_declared() -> (
    None
):
    session, engine, object_store = await build_session()
    try:
        await _seed_credential(session, name="OPENAI_API_KEY", value="sk-test")
        await _seed_credential(session, name="CUSTOM_TOOL_TOKEN", value="ct-test")
        await session.commit()

        manifest_yaml = _manifest_yaml(
            sandbox={
                "provider": "e2b",
                "provider_api_key_secret": "E2B_API_KEY",
                "dockerfile": "Dockerfile",
                "secrets": ["CUSTOM_TOOL_TOKEN"],
            },
            llm={
                "model": "gpt-4o",
                "base_url": "https://api.openai.com/v1",
                "api_key_secret": "OPENAI_API_KEY",
            },
        )
        archive_bytes = _build_bundle_archive_bytes(manifest_yaml, b"FROM alpine\n")
        snapshot = await _ingest_snapshot(
            session, object_store=object_store, archive_bytes=archive_bytes
        )
        await session.commit()

        service = _build_publishing_service(session, object_store)

        created = await service.create_agent(
            session,
            CreateAgentRequest(
                name="support-agent",
                source_snapshot_id=snapshot.id,
            ),
            principal_id=DEFAULT_ORG_ID,
        )
        assert created.version_id
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_publish_agent_version_with_manifest_sandbox() -> None:
    session, engine, object_store = await build_session()
    try:
        archive_bytes = _build_bundle_archive_bytes(MANIFEST_YAML, b"FROM alpine\n")
        snapshot = await _ingest_snapshot(
            session, object_store=object_store, archive_bytes=archive_bytes
        )
        await session.commit()

        resolver = OrganizationCredentialResolver(
            _SessionFactoryShim(session),
            cipher=InsecureTestCredentialCipher(),
        )
        service = AgentPublishingService(
            object_store=object_store,
            organization_credential_resolver=resolver,
            prepared_runtime_builder=InMemoryPreparedRuntimeBuilder(),
        )
        created = await service.create_agent(
            session,
            CreateAgentRequest(
                name="support-agent",
                source_snapshot_id=snapshot.id,
            ),
            principal_id=DEFAULT_ORG_ID,
        )

        second_snapshot = await _ingest_snapshot(
            session,
            object_store=object_store,
            archive_bytes=archive_bytes,
            snapshot_id="src_v2",
        )
        await session.commit()

        published = await service.publish_agent_version(
            session,
            PublishAgentVersionRequest(
                agent_id=created.agent_id,
                source_snapshot_id=second_snapshot.id,
            ),
            principal_id=DEFAULT_ORG_ID,
        )
        agent = await session.get(Agent, created.agent_id)
        assert agent is not None
        assert agent.active_version_id == published.version_id
    finally:
        await session.close()
        await engine.dispose()


class _FailingPreparedRuntimeBuilder:
    async def build_prepared_runtime(self, request):  # noqa: ANN001
        raise PreparedRuntimeBuildFailure("bad template")

    async def delete_prepared_runtime(self, request):  # noqa: ANN001
        return None


class _FailingPlatformBuilder:
    async def build_prepared_runtime(self, request):  # noqa: ANN001
        raise PreparedRuntimeBuildPlatformError("platform unavailable")

    async def delete_prepared_runtime(self, request):  # noqa: ANN001
        return None


class _CapturingPreparedRuntimeBuilder:
    def __init__(self) -> None:
        self.requests = []

    async def build_prepared_runtime(self, request):  # noqa: ANN001
        self.requests.append(request)
        return PreparedRuntimeBuildResult(
            provider=request.provider,
            prepared_ref=f"prepared-{request.version_id}",
            metadata_json={"template_id": f"tpl_{request.version_id}"},
        )

    async def delete_prepared_runtime(self, request):  # noqa: ANN001
        return None


@pytest.mark.asyncio
async def test_create_agent_with_existing_name_publishes_new_version() -> None:
    session, engine, object_store = await build_session()
    try:
        archive_bytes = _build_bundle_archive_bytes(MANIFEST_YAML, b"FROM alpine\n")
        first_snapshot = await _ingest_snapshot(
            session, object_store=object_store, archive_bytes=archive_bytes
        )
        second_snapshot = await _ingest_snapshot(
            session,
            object_store=object_store,
            archive_bytes=archive_bytes,
            snapshot_id="src_same_name_v2",
        )
        await session.commit()
        service = _build_publishing_service(session, object_store)

        first = await service.create_agent(
            session,
            CreateAgentRequest(source_snapshot_id=first_snapshot.id),
            principal_id=DEFAULT_ORG_ID,
        )
        second = await service.create_agent(
            session,
            CreateAgentRequest(source_snapshot_id=second_snapshot.id),
            principal_id=DEFAULT_ORG_ID,
        )

        agents = await service.list_agents(session, principal_id=DEFAULT_ORG_ID)
        assert len(agents) == 1
        assert second.agent_id == first.agent_id
        assert second.version_id != first.version_id
        assert second.active_version_id == second.version_id
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_create_agent_rechecks_name_after_publish_lease_commit() -> None:
    session, engine, object_store = await build_session()
    try:
        archive_bytes = _build_bundle_archive_bytes(MANIFEST_YAML, b"FROM alpine\n")
        snapshot = await _ingest_snapshot(
            session, object_store=object_store, archive_bytes=archive_bytes
        )
        await session.commit()
        service = _build_publishing_service(session, object_store)
        original_acquire_publish_lease = service._acquire_publish_lease
        injected = False

        async def injecting_acquire_publish_lease(
            session: AsyncSession,
            source_snapshot_id: str,
        ) -> None:
            nonlocal injected
            await original_acquire_publish_lease(session, source_snapshot_id)
            if injected:
                return
            injected = True
            session.add(
                Agent(
                    id="agt_concurrent_name_winner",
                    name="support-agent",
                    organization_id=DEFAULT_ORG_ID,
                )
            )
            await session.commit()

        service._acquire_publish_lease = injecting_acquire_publish_lease  # type: ignore[method-assign]

        created = await service.create_agent(
            session,
            CreateAgentRequest(source_snapshot_id=snapshot.id),
            principal_id=DEFAULT_ORG_ID,
        )

        agents = await service.list_agents(session, principal_id=DEFAULT_ORG_ID)
        assert len(agents) == 1
        assert created.agent_id == "agt_concurrent_name_winner"
        assert agents[0].active_version_id == created.version_id
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_create_agent_matches_exact_existing_name() -> None:
    session, engine, object_store = await build_session()
    try:
        archive_bytes = _build_bundle_archive_bytes(
            _manifest_yaml(name="Support Agent"), b"FROM alpine\n"
        )
        first_snapshot = await _ingest_snapshot(
            session, object_store=object_store, archive_bytes=archive_bytes
        )
        second_snapshot = await _ingest_snapshot(
            session,
            object_store=object_store,
            archive_bytes=archive_bytes,
            snapshot_id="src_exact_name_v2",
        )
        await session.commit()
        service = _build_publishing_service(session, object_store)

        first = await service.create_agent(
            session,
            CreateAgentRequest(source_snapshot_id=first_snapshot.id),
            principal_id=DEFAULT_ORG_ID,
        )
        second = await service.create_agent(
            session,
            CreateAgentRequest(source_snapshot_id=second_snapshot.id),
            principal_id=DEFAULT_ORG_ID,
        )

        assert second.agent_id == first.agent_id
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_create_agent_allows_same_name_in_different_organizations() -> None:
    other_org_id = "org_principal_456"
    session, engine, object_store = await build_session()
    try:
        await seed_organization_credential(
            session,
            organization_id=other_org_id,
            name=E2B_CREDENTIAL_NAME,
            value=E2B_CREDENTIAL_VALUE,
        )
        await _seed_credential(
            session,
            organization_id=other_org_id,
            name=OPENROUTER_CREDENTIAL_NAME,
            value=OPENROUTER_CREDENTIAL_VALUE,
        )
        archive_bytes = _build_bundle_archive_bytes(MANIFEST_YAML, b"FROM alpine\n")
        first_snapshot = await _ingest_snapshot(
            session, object_store=object_store, archive_bytes=archive_bytes
        )
        second_snapshot = await _ingest_snapshot(
            session,
            object_store=object_store,
            archive_bytes=archive_bytes,
            snapshot_id="src_other_org",
            organization_id=other_org_id,
        )
        await session.commit()
        service = _build_publishing_service(session, object_store)

        first = await service.create_agent(
            session,
            CreateAgentRequest(source_snapshot_id=first_snapshot.id),
            principal_id=DEFAULT_ORG_ID,
        )
        second = await service.create_agent(
            session,
            CreateAgentRequest(source_snapshot_id=second_snapshot.id),
            principal_id=other_org_id,
        )

        assert second.agent_id != first.agent_id
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_create_agent_rejects_ambiguous_existing_name() -> None:
    session, engine, object_store = await build_session()
    try:
        session.add_all(
            [
                Agent(
                    id="agt_duplicate_1",
                    name="support-agent",
                    organization_id=DEFAULT_ORG_ID,
                ),
                Agent(
                    id="agt_duplicate_2",
                    name="support-agent",
                    organization_id=DEFAULT_ORG_ID,
                ),
            ]
        )
        archive_bytes = _build_bundle_archive_bytes(MANIFEST_YAML, b"FROM alpine\n")
        snapshot = await _ingest_snapshot(
            session, object_store=object_store, archive_bytes=archive_bytes
        )
        await session.commit()
        service = _build_publishing_service(session, object_store)

        with pytest.raises(AgentNameAmbiguousError) as excinfo:
            await service.create_agent(
                session,
                CreateAgentRequest(source_snapshot_id=snapshot.id),
                principal_id=DEFAULT_ORG_ID,
            )

        assert [agent["id"] for agent in excinfo.value.agents] == [
            "agt_duplicate_1",
            "agt_duplicate_2",
        ]
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_create_agent_surfaces_prepared_runtime_failure() -> None:
    session, engine, object_store = await build_session()
    try:
        archive_bytes = _build_bundle_archive_bytes(MANIFEST_YAML, b"FROM alpine\n")
        snapshot = await _ingest_snapshot(
            session, object_store=object_store, archive_bytes=archive_bytes
        )
        await session.commit()

        resolver = OrganizationCredentialResolver(
            _SessionFactoryShim(session),
            cipher=InsecureTestCredentialCipher(),
        )
        service = AgentPublishingService(
            object_store=object_store,
            organization_credential_resolver=resolver,
            prepared_runtime_builder=_FailingPreparedRuntimeBuilder(),
        )

        with pytest.raises(PreparedRuntimeBuildError):
            await service.create_agent(
                session,
                CreateAgentRequest(
                    name="support-agent",
                    source_snapshot_id=snapshot.id,
                ),
                principal_id=DEFAULT_ORG_ID,
            )
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_create_agent_surfaces_prepared_runtime_platform_failure() -> None:
    session, engine, object_store = await build_session()
    try:
        archive_bytes = _build_bundle_archive_bytes(MANIFEST_YAML, b"FROM alpine\n")
        snapshot = await _ingest_snapshot(
            session, object_store=object_store, archive_bytes=archive_bytes
        )
        await session.commit()

        resolver = OrganizationCredentialResolver(
            _SessionFactoryShim(session),
            cipher=InsecureTestCredentialCipher(),
        )
        service = AgentPublishingService(
            object_store=object_store,
            organization_credential_resolver=resolver,
            prepared_runtime_builder=_FailingPlatformBuilder(),
        )

        with pytest.raises(ApplicationPreparedRuntimeBuildPlatformError):
            await service.create_agent(
                session,
                CreateAgentRequest(
                    name="support-agent",
                    source_snapshot_id=snapshot.id,
                ),
                principal_id=DEFAULT_ORG_ID,
            )
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_create_agent_only_requests_managed_tool_runtimes_for_main_tools() -> (
    None
):
    session, engine, object_store = await build_session()
    try:
        manifest_yaml = _manifest_yaml(
            custom_tools=[
                {"name": "repo_search", "path": "tools/repo_search", "kind": "main"},
                {"name": "py_lookup", "path": "tools/py_lookup", "kind": "main"},
            ],
        )
        archive_bytes = _build_bundle_archive_bytes(
            manifest_yaml,
            b"FROM node:20-bookworm\n",
            extra_files={
                "tools/repo_search/tool.yml": (
                    "\n".join(
                        [
                            "name: repo_search",
                            "description: Search the checked-out repository.",
                            "input_schema: input.schema.json",
                            "runtime: typescript",
                            "handler: handler.ts:main",
                        ]
                    )
                    + "\n"
                ).encode("utf-8"),
                "tools/repo_search/input.schema.json": (
                    b'{"type":"object","properties":{"query":{"type":"string"}}}'
                ),
                "tools/repo_search/handler.ts": (
                    b"export async function main(input) { return input; }\n"
                ),
                "tools/py_lookup/tool.yml": (
                    "\n".join(
                        [
                            "name: py_lookup",
                            "description: Python lookup tool.",
                            "input_schema: input.schema.json",
                            "runtime: python",
                            "handler: handler.py:main",
                        ]
                    )
                    + "\n"
                ).encode("utf-8"),
                "tools/py_lookup/input.schema.json": (
                    b'{"type":"object","properties":{"query":{"type":"string"}}}'
                ),
                "tools/py_lookup/handler.py": (b"def main(input):\n    return input\n"),
                "tools/local_only/tool.yml": (
                    "\n".join(
                        [
                            "name: local_only",
                            "description: Client-side tool.",
                            "input_schema: input.schema.json",
                            "runtime: typescript",
                            "handler: handler.ts:main",
                        ]
                    )
                    + "\n"
                ).encode("utf-8"),
                "tools/local_only/input.schema.json": (
                    b'{"type":"object","properties":{"query":{"type":"string"}}}'
                ),
                "tools/local_only/handler.ts": (
                    b"export async function main(input) { return input; }\n"
                ),
            },
        )
        snapshot = await _ingest_snapshot(
            session, object_store=object_store, archive_bytes=archive_bytes
        )
        await session.commit()

        resolver = OrganizationCredentialResolver(
            _SessionFactoryShim(session),
            cipher=InsecureTestCredentialCipher(),
        )
        builder = _CapturingPreparedRuntimeBuilder()
        service = AgentPublishingService(
            object_store=object_store,
            organization_credential_resolver=resolver,
            prepared_runtime_builder=builder,
        )
        await service.create_agent(
            session,
            CreateAgentRequest(
                name="support-agent",
                source_snapshot_id=snapshot.id,
            ),
            principal_id=DEFAULT_ORG_ID,
        )

        assert len(builder.requests) == 1
        assert builder.requests[0].managed_tool_runtimes == ("python", "typescript")
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_create_agent_rejects_name_override_that_conflicts_with_manifest() -> (
    None
):
    session, engine, object_store = await build_session()
    try:
        archive_bytes = _build_bundle_archive_bytes(MANIFEST_YAML, b"FROM alpine\n")
        snapshot = await _ingest_snapshot(
            session, object_store=object_store, archive_bytes=archive_bytes
        )
        await session.commit()

        resolver = OrganizationCredentialResolver(
            _SessionFactoryShim(session),
            cipher=InsecureTestCredentialCipher(),
        )
        service = AgentPublishingService(
            object_store=object_store,
            organization_credential_resolver=resolver,
            prepared_runtime_builder=InMemoryPreparedRuntimeBuilder(),
        )

        with pytest.raises(ManifestValidationError):
            await service.create_agent(
                session,
                CreateAgentRequest(
                    name="other-agent",
                    source_snapshot_id=snapshot.id,
                ),
                principal_id=DEFAULT_ORG_ID,
            )
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_inline_publishing_creates_agent_from_manifest_sandbox_bundle() -> None:
    session, engine, object_store = await build_session()
    try:
        archive_bytes = _build_bundle_archive_bytes(MANIFEST_YAML, b"FROM alpine\n")
        resolver = OrganizationCredentialResolver(
            _SessionFactoryShim(session),
            cipher=InsecureTestCredentialCipher(),
        )
        publishing_service = AgentPublishingService(
            object_store=object_store,
            organization_credential_resolver=resolver,
            prepared_runtime_builder=InMemoryPreparedRuntimeBuilder(),
        )
        snapshot_service = SourceSnapshotService(
            bucket="source-bucket", object_store=object_store
        )
        inline_service = InlineAgentPublishingService(
            session=session,
            source_snapshot_service=snapshot_service,
            publishing_service=publishing_service,
        )

        result = await inline_service.create_agent(
            CreateInlineAgentRequest(
                name="support-agent",
                source=InlineSourceBundle(
                    archive_bytes=archive_bytes,
                    archive_sha256=hashlib.sha256(archive_bytes).hexdigest(),
                    size_bytes=len(archive_bytes),
                ),
            ),
            principal_id=DEFAULT_ORG_ID,
        )
        assert result.agent_id.startswith("agt_")

        second = _build_bundle_archive_bytes(MANIFEST_YAML, b"FROM alpine\n")
        published = await inline_service.publish_agent_version(
            PublishInlineAgentVersionRequest(
                agent_id=result.agent_id,
                source=InlineSourceBundle(
                    archive_bytes=second,
                    archive_sha256=hashlib.sha256(second).hexdigest(),
                    size_bytes=len(second),
                ),
            ),
            principal_id=DEFAULT_ORG_ID,
        )
        assert published.version_id != result.version_id
    finally:
        await session.close()
        await engine.dispose()


def _manifest_with_built_in_tools(
    entries: list[dict[str, str]],
) -> AgentManifest:
    return AgentManifest.from_object(
        {
            "name": "support-agent",
            "harness": "pi",
            "instructions": {"system": "prompts/system.md"},
            "llm": {"model": "openai/gpt-5.5"},
            "sandbox": {
                "provider": "e2b",
                "provider_api_key_secret": "E2B_API_KEY",
                "dockerfile": "Dockerfile",
            },
            "built_in_tools": entries,
            "custom_tools": [],
        }
    )


def test_merge_tool_profile_writes_selected_builtins() -> None:
    manifest = _manifest_with_built_in_tools(
        [
            {"name": "grep", "execution_mode": "main"},
            {"name": "ls", "execution_mode": "main"},
        ]
    )

    merged = _merge_manifest_tool_profile(None, manifest=manifest)

    assert merged["agent_host"]["managed_resources"]["tool_profile"] == {
        "builtin_tools": ["grep", "ls"]
    }


def test_merge_tool_profile_writes_empty_builtins_when_empty() -> None:
    manifest = _manifest_with_built_in_tools([])

    merged = _merge_manifest_tool_profile(None, manifest=manifest)

    assert merged["agent_host"]["managed_resources"]["tool_profile"] == {
        "builtin_tools": []
    }


def test_merge_tool_profile_rejects_unknown_name() -> None:
    manifest = _manifest_with_built_in_tools(
        [{"name": "banana", "execution_mode": "main"}]
    )

    with pytest.raises(ManifestValidationError) as excinfo:
        _merge_manifest_tool_profile(None, manifest=manifest)

    message = str(excinfo.value)
    assert "banana" in message
    assert "built_in_tools[0]" in message
    assert "bash" in message and "read" in message


def test_merge_agents_md_writes_into_managed_resources() -> None:
    merged = _merge_manifest_agents_md(None, agents_md="# Conventions\n")

    assert merged["agent_host"]["managed_resources"]["agents_md"] == ("# Conventions\n")


def test_merge_agents_md_preserves_existing_managed_resources() -> None:
    existing = {
        "agent_host": {
            "managed_resources": {
                "system_prompt": "hi",
                "tool_profile": {"builtin_tools": ["read"]},
            }
        }
    }

    merged = _merge_manifest_agents_md(existing, agents_md="# Conventions\n")

    managed = merged["agent_host"]["managed_resources"]
    assert managed["system_prompt"] == "hi"
    assert managed["tool_profile"] == {"builtin_tools": ["read"]}
    assert managed["agents_md"] == "# Conventions\n"


def test_merge_tool_profile_preserves_existing_metadata() -> None:
    manifest = _manifest_with_built_in_tools(
        [{"name": "grep", "execution_mode": "main"}]
    )
    existing = {
        "agent_host": {
            "managed_resources": {
                "system_prompt": "hi",
                "agents_md": "# Conventions\n",
            },
            "other": {"untouched": True},
        }
    }

    merged = _merge_manifest_tool_profile(existing, manifest=manifest)

    managed = merged["agent_host"]["managed_resources"]
    assert managed["system_prompt"] == "hi"
    assert managed["agents_md"] == "# Conventions\n"
    assert managed["tool_profile"] == {"builtin_tools": ["grep"]}
    assert merged["agent_host"]["other"] == {"untouched": True}
    assert existing["agent_host"]["managed_resources"].get("tool_profile") is None


@pytest.mark.asyncio
async def test_delete_source_snapshot_refuses_while_publish_lease_held() -> None:
    from datetime import UTC, datetime, timedelta

    session, engine, object_store = await build_session()
    try:
        archive_bytes = _build_bundle_archive_bytes(MANIFEST_YAML, b"FROM alpine\n")
        snapshot = await _ingest_snapshot(
            session, object_store=object_store, archive_bytes=archive_bytes
        )
        snapshot.publish_lease_expires_at = (
            datetime.now(tz=UTC) + PUBLISH_LEASE_DURATION
        )
        await session.commit()

        snapshot_service = SourceSnapshotService(
            bucket="source-bucket", object_store=object_store
        )
        with pytest.raises(SourceSnapshotInUseError) as excinfo:
            await snapshot_service.delete_source_snapshot(
                session,
                snapshot.id,
                principal_id=DEFAULT_ORG_ID,
            )
        assert "currently being published" in str(excinfo.value)

        # Expired lease should not block a delete (self-healing).
        snapshot.publish_lease_expires_at = datetime.now(tz=UTC) - timedelta(minutes=1)
        await session.commit()
        await snapshot_service.delete_source_snapshot(
            session,
            snapshot.id,
            principal_id=DEFAULT_ORG_ID,
        )
        assert await session.get(SourceSnapshot, snapshot.id) is None
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_create_agent_converts_fk_violation_into_source_snapshot_in_use(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sqlalchemy.exc import IntegrityError

    session, engine, object_store = await build_session()
    try:
        archive_bytes = _build_bundle_archive_bytes(MANIFEST_YAML, b"FROM alpine\n")
        snapshot = await _ingest_snapshot(
            session, object_store=object_store, archive_bytes=archive_bytes
        )
        await session.commit()

        resolver = OrganizationCredentialResolver(
            _SessionFactoryShim(session),
            cipher=InsecureTestCredentialCipher(),
        )
        service = AgentPublishingService(
            object_store=object_store,
            organization_credential_resolver=resolver,
            prepared_runtime_builder=InMemoryPreparedRuntimeBuilder(),
        )

        # Simulate a delete committing between _build_prepared_runtime and flush:
        # the flush observes the missing parent row and raises IntegrityError.
        original_flush = session.flush
        raised = {"done": False}

        async def _flush_once_with_fk_violation(*args, **kwargs):  # noqa: ANN002, ANN003
            if not raised["done"]:
                raised["done"] = True
                raise IntegrityError(
                    "INSERT", params=None, orig=Exception("FK violation simulated")
                )
            return await original_flush(*args, **kwargs)

        monkeypatch.setattr(session, "flush", _flush_once_with_fk_violation)

        with pytest.raises(SourceSnapshotInUseError) as excinfo:
            await service.create_agent(
                session,
                CreateAgentRequest(
                    name="support-agent",
                    source_snapshot_id=snapshot.id,
                ),
                principal_id=DEFAULT_ORG_ID,
            )
        assert "deleted before publish" in str(excinfo.value)
    finally:
        await session.close()
        await engine.dispose()
