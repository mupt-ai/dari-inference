from __future__ import annotations

import base64
import hashlib
import io
import tarfile
from collections.abc import Sequence
from types import SimpleNamespace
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
    AgentAccessError,
    AgentNotFoundError,
    publishing as publishing_module,
    AgentNameAmbiguousError,
    AgentPublishingService,
    InlineAgentPublishingService,
    ManifestValidationError,
    PreparedRuntimeBuildError,
    PreparedRuntimeBuildPlatformError as ApplicationPreparedRuntimeBuildPlatformError,
    SourceSnapshotInUseError,
    SourceSnapshotService,
    SourceSnapshotAccessError,
    SourceSnapshotNotFoundError,
    SourceSnapshotNotReadyError,
)
from agent_host.application.publishing import (
    PUBLISH_LEASE_DURATION,
    _build_prepared_runtime_request,
    _direct_model_body,
    _merge_manifest_agents_md,
    _merge_manifest_tool_profile,
    _validate_model_backend,
)
from agent_host.contracts import (
    AgentManifest,
    BuiltInTool,
    CreateAgentRequest,
    direct_model_backend,
    CreateInlineAgentRequest,
    InlineSourceBundle,
    ManifestHarness,
    PublishAgentVersionRequest,
    PublishInlineAgentVersionRequest,
    router_model_backend,
)
from agent_host.db import (
    Agent,
    ModelRouter,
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
BASETEN_CREDENTIAL_NAME = "BASETEN_API_KEY"
BASETEN_CREDENTIAL_VALUE = "baseten-secret"
MODAL_CREDENTIAL_NAME = "MODAL_TOKEN"
MODAL_CREDENTIAL_VALUE = "ak-token:as-secret"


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
        name=BASETEN_CREDENTIAL_NAME,
        value=BASETEN_CREDENTIAL_VALUE,
    )
    await _seed_credential(
        session,
        name=MODAL_CREDENTIAL_NAME,
        value=MODAL_CREDENTIAL_VALUE,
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


async def _seed_model_router(
    session: AsyncSession,
    *,
    router_id: str = "rtr_123",
    organization_id: str = DEFAULT_ORG_ID,
) -> None:
    session.add(
        ModelRouter(
            id=router_id,
            organization_id=organization_id,
            name="Agent router",
            provider_names=["openai"],
            provider_keys_ciphertext=base64.b64encode(b"{}").decode("ascii"),
            provider_keys_kms_key_name="test-kms://local",
            created_by_user_id=f"usr_{organization_id}",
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
            "provider": "baseten",
            "model": "deepseek-ai/DeepSeek-V4-Pro",
            "api_key_secret": BASETEN_CREDENTIAL_NAME,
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
            "llm": {
                "provider": "baseten",
                "model": "deepseek-ai/DeepSeek-V4-Pro",
            },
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


def test_manifest_model_backend_metadata_precedence() -> None:
    manifest = AgentManifest(model_backend=router_model_backend("rtr_manifest"))
    prior = {"agent_host": {"model_backend": {"kind": "router", "router_id": "rtr_ui"}}}
    prior_direct = {"agent_host": {"model_backend": {"kind": "direct"}}}
    explicit = {"agent_host": {"model_backend": {"kind": "direct"}}}

    assert (
        publishing_module._resolve_requested_runtime_metadata(
            explicit,
            prior_runtime_metadata=prior,
            manifest=manifest,
        )
        == explicit
    )
    resolved = publishing_module._resolve_requested_runtime_metadata(
        None,
        prior_runtime_metadata=prior,
        manifest=manifest,
    )
    assert resolved is not None
    assert resolved["agent_host"]["model_backend"] == {
        "kind": "router",
        "router_id": "rtr_manifest",
    }
    assert (
        publishing_module._resolve_requested_runtime_metadata(
            None,
            prior_runtime_metadata=prior,
            manifest=AgentManifest(),
        )
        == prior
    )
    resolved_direct = publishing_module._resolve_requested_runtime_metadata(
        {"agent_host": {"other": True}},
        prior_runtime_metadata=prior_direct,
        manifest=manifest,
    )
    assert resolved_direct == {
        "agent_host": {"other": True, "model_backend": {"kind": "direct"}}
    }


@pytest.mark.asyncio
async def test_model_backend_helpers_cover_invalid_and_direct_metadata_paths() -> None:
    assert _direct_model_body("not-a-manifest") is None
    assert _direct_model_body({"name": "no-llm"}) is None

    session, engine, object_store = await build_session()
    try:
        await _validate_model_backend(
            session,
            principal_id=DEFAULT_ORG_ID,
            runtime_metadata={"agent_host": {"model_backend": {"kind": "direct"}}},
        )
        with pytest.raises(ManifestValidationError, match="kind must be"):
            await _validate_model_backend(
                session,
                principal_id=DEFAULT_ORG_ID,
                runtime_metadata={"agent_host": {"model_backend": {"kind": "unknown"}}},
            )
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_publish_agent_version_releases_lease_when_model_backend_invalid() -> (
    None
):
    session, engine, object_store = await build_session()
    try:
        archive_bytes = _build_bundle_archive_bytes(MANIFEST_YAML, b"FROM alpine\n")
        snapshot = await _ingest_snapshot(
            session, object_store=object_store, archive_bytes=archive_bytes
        )
        agent = Agent(
            id="agt_invalid_backend_lease",
            name="support-agent",
            organization_id=DEFAULT_ORG_ID,
            active_version_id=None,
        )
        session.add(agent)
        await session.commit()

        service = _build_publishing_service(session, object_store)
        with pytest.raises(
            ManifestValidationError, match="Unknown router 'rtr_missing'"
        ):
            await service.publish_agent_version(
                session,
                PublishAgentVersionRequest(
                    agent_id=agent.id,
                    source_snapshot_id=snapshot.id,
                    runtime_metadata={
                        "agent_host": {
                            "model_backend": {
                                "kind": "router",
                                "router_id": "rtr_missing",
                            }
                        }
                    },
                ),
                principal_id=DEFAULT_ORG_ID,
            )

        reloaded_snapshot = await session.get(SourceSnapshot, snapshot.id)
        assert reloaded_snapshot is not None
        assert reloaded_snapshot.publish_lease_expires_at is None
    finally:
        await session.close()
        await engine.dispose()


def test_model_backend_response_direct_model_body() -> None:
    body = _direct_model_body(_build_manifest().to_dict())

    assert body is not None
    assert body.provider == "baseten"
    assert body.model == "deepseek-ai/DeepSeek-V4-Pro"
    assert body.llm_id == "default"


def test_publishing_service_rejects_invalid_local_limits() -> None:
    resolver = OrganizationCredentialResolver(
        lambda: object(),
        cipher=InsecureTestCredentialCipher(),
    )
    with pytest.raises(ValueError, match="max_source_snapshot_archive_size_bytes"):
        AgentPublishingService(
            object_store=InMemorySourceSnapshotObjectStore(),
            organization_credential_resolver=resolver,
            prepared_runtime_builder=InMemoryPreparedRuntimeBuilder(),
            max_source_snapshot_archive_size_bytes=0,
        )


def test_prepared_runtime_request_requires_manifest_harness() -> None:
    with pytest.raises(RuntimeError, match="Manifest harness is required"):
        _build_prepared_runtime_request(
            manifest=AgentManifest(),
            source_archive_bytes=b"archive",
            version_id="ver_123",
            provider_api_key="secret",
        )


@pytest.mark.asyncio
async def test_model_backend_rejects_agent_without_active_version() -> None:
    session, engine, object_store = await build_session()
    try:
        agent = Agent(
            id="agt_no_active_version",
            name="agent",
            name_normalized="agent",
            organization_id=DEFAULT_ORG_ID,
            active_version_id=None,
        )
        session.add(agent)
        await session.commit()
        service = _build_publishing_service(session, object_store)

        with pytest.raises(ManifestValidationError, match="active version"):
            await service.get_agent_model_backend(
                session,
                agent_id=agent.id,
                principal_id=DEFAULT_ORG_ID,
            )
        with pytest.raises(ManifestValidationError, match="active version"):
            await service.update_agent_model_backend(
                session,
                agent_id=agent.id,
                principal_id=DEFAULT_ORG_ID,
                backend=direct_model_backend(),
            )
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_update_agent_model_backend_rejects_active_version_without_snapshot() -> (
    None
):
    session, engine, object_store = await build_session()
    try:
        agent = Agent(
            id="agt_no_snapshot",
            name="agent",
            name_normalized="agent",
            organization_id=DEFAULT_ORG_ID,
            active_version_id=None,
        )
        version = Version(
            id="ver_no_snapshot",
            agent_id=agent.id,
            source_snapshot_id=None,
            manifest_json={"llm": {"model": "openai/gpt-5.5"}},
            source_bundle_key="bundle.tgz",
            source_metadata=None,
            runtime_metadata_json=None,
        )
        session.add_all([agent, version])
        await session.flush()
        agent.active_version_id = version.id
        await session.commit()
        service = _build_publishing_service(session, object_store)

        with pytest.raises(ManifestValidationError, match="source snapshot"):
            await service.update_agent_model_backend(
                session,
                agent_id=agent.id,
                principal_id=DEFAULT_ORG_ID,
                backend=direct_model_backend(),
            )
    finally:
        await session.close()
        await engine.dispose()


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
async def test_create_agent_plumbs_modal_sandbox_into_build_request() -> None:
    manifest_yaml = _manifest_yaml(
        sandbox={
            "provider": "modal",
            "provider_api_key_secret": MODAL_CREDENTIAL_NAME,
            "dockerfile": "Dockerfile",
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
        assert request.provider is ExecutionBackendProvider.MODAL
        assert request.provider_api_key == MODAL_CREDENTIAL_VALUE
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_publish_rechecks_ready_snapshot_integrity_before_materializing() -> None:
    session, engine, object_store = await build_session()
    try:
        archive_bytes = _build_bundle_archive_bytes(MANIFEST_YAML, b"FROM alpine\n")
        snapshot = await _ingest_snapshot(
            session,
            object_store=object_store,
            archive_bytes=archive_bytes,
        )
        tampered = archive_bytes[:-1] + (b"0" if archive_bytes[-1:] != b"0" else b"1")
        await object_store.write_object(
            bucket=snapshot.bucket,
            object_key=snapshot.object_key,
            content_type="application/gzip",
            payload=tampered,
        )
        service = _build_publishing_service(session, object_store)

        with pytest.raises(SourceSnapshotNotReadyError, match="integrity"):
            await service.create_agent(
                session,
                CreateAgentRequest(source_snapshot_id=snapshot.id),
                principal_id=DEFAULT_ORG_ID,
            )
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_create_agent_uses_manifest_router_backend_without_llm() -> None:
    session, engine, object_store = await build_session()
    try:
        await _seed_model_router(session, router_id="rtr_manifest")
        manifest_yaml = yaml.safe_dump(
            {
                "name": "router-agent",
                "harness": "pi",
                "instructions": {"system": "prompts/system.md"},
                "model_backend": {"router_id": "rtr_manifest"},
                "sandbox": {
                    "provider": "e2b",
                    "provider_api_key_secret": "E2B_API_KEY",
                    "dockerfile": "Dockerfile",
                },
            },
            sort_keys=False,
        ).encode("utf-8")
        archive_bytes = _build_bundle_archive_bytes(manifest_yaml, b"FROM alpine\n")
        snapshot = await _ingest_snapshot(
            session, object_store=object_store, archive_bytes=archive_bytes
        )
        await session.commit()

        service = _build_publishing_service(session, object_store)
        result = await service.create_agent(
            session,
            CreateAgentRequest(source_snapshot_id=snapshot.id),
            principal_id=DEFAULT_ORG_ID,
        )

        version = await session.get(Version, result.version_id)
        assert version is not None
        assert "llm" not in version.manifest_json
        assert version.manifest_json["model_backend"] == {
            "kind": "router",
            "router_id": "rtr_manifest",
        }
        assert version.runtime_metadata_json["agent_host"]["model_backend"] == {
            "kind": "router",
            "router_id": "rtr_manifest",
        }
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_update_model_backend_overrides_manifest_router_to_direct() -> None:
    session, engine, object_store = await build_session()
    try:
        await _seed_model_router(session, router_id="rtr_manifest")
        manifest_yaml = _manifest_yaml(
            model_backend={"router_id": "rtr_manifest"},
        )
        archive_bytes = _build_bundle_archive_bytes(manifest_yaml, b"FROM alpine\n")
        snapshot = await _ingest_snapshot(
            session, object_store=object_store, archive_bytes=archive_bytes
        )
        await session.commit()

        service = _build_publishing_service(session, object_store)
        created = await service.create_agent(
            session,
            CreateAgentRequest(source_snapshot_id=snapshot.id),
            principal_id=DEFAULT_ORG_ID,
        )

        updated = await service.update_agent_model_backend(
            session,
            agent_id=created.agent_id,
            principal_id=DEFAULT_ORG_ID,
            backend=direct_model_backend(),
        )

        version = await session.get(Version, updated.active_version_id)
        assert version is not None
        assert updated.backend.kind == "direct"
        assert version.manifest_json["model_backend"] == {
            "kind": "router",
            "router_id": "rtr_manifest",
        }
        assert version.runtime_metadata_json["agent_host"]["model_backend"] == {
            "kind": "direct"
        }

        republish_snapshot = await _ingest_snapshot(
            session,
            object_store=object_store,
            archive_bytes=archive_bytes,
            snapshot_id="src_direct_republish",
        )
        await session.commit()
        republished = await service.publish_agent_version(
            session,
            PublishAgentVersionRequest(
                agent_id=created.agent_id,
                source_snapshot_id=republish_snapshot.id,
            ),
            principal_id=DEFAULT_ORG_ID,
        )
        republished_version = await session.get(Version, republished.version_id)
        assert republished_version is not None
        assert republished_version.runtime_metadata_json["agent_host"][
            "model_backend"
        ] == {"kind": "direct"}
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
            name=BASETEN_CREDENTIAL_NAME,
            value=BASETEN_CREDENTIAL_VALUE,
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
async def test_create_agent_only_requests_host_tool_runtimes_for_main_tools() -> None:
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
        assert builder.requests[0].host_tool_runtimes == ("python", "typescript")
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


def _tar_bytes(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, payload in files.items():
            info = tarfile.TarInfo(name=name)
            info.size = len(payload)
            archive.addfile(info, io.BytesIO(payload))
    return buffer.getvalue()


@pytest.mark.asyncio
async def test_publish_agent_version_converts_fk_violation_into_source_snapshot_in_use(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sqlalchemy.exc import IntegrityError

    session, engine, object_store = await build_session()
    try:
        archive_bytes = _build_bundle_archive_bytes(MANIFEST_YAML, b"FROM alpine\n")
        first_snapshot = await _ingest_snapshot(
            session, object_store=object_store, archive_bytes=archive_bytes
        )
        await session.commit()
        service = _build_publishing_service(session, object_store)
        created = await service.create_agent(
            session,
            CreateAgentRequest(source_snapshot_id=first_snapshot.id),
            principal_id=DEFAULT_ORG_ID,
        )
        second_snapshot = await _ingest_snapshot(
            session,
            object_store=object_store,
            archive_bytes=archive_bytes,
            snapshot_id="src_publish_fk",
        )
        await session.commit()
        original_flush = session.flush
        raised = False

        async def _flush_once_with_fk_violation(*args, **kwargs):  # noqa: ANN002, ANN003
            nonlocal raised
            if not raised:
                raised = True
                raise IntegrityError(
                    "INSERT", params=None, orig=Exception("FK violation simulated")
                )
            return await original_flush(*args, **kwargs)

        monkeypatch.setattr(session, "flush", _flush_once_with_fk_violation)

        with pytest.raises(SourceSnapshotInUseError, match="deleted before publish"):
            await service.publish_agent_version(
                session,
                PublishAgentVersionRequest(
                    agent_id=created.agent_id,
                    source_snapshot_id=second_snapshot.id,
                ),
                principal_id=DEFAULT_ORG_ID,
            )
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_create_agent_recheck_surfaces_ambiguous_name_after_lease_commit() -> (
    None
):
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
            session.add_all(
                [
                    Agent(
                        id="agt_concurrent_duplicate_1",
                        name="support-agent",
                        organization_id=DEFAULT_ORG_ID,
                    ),
                    Agent(
                        id="agt_concurrent_duplicate_2",
                        name="support-agent",
                        organization_id=DEFAULT_ORG_ID,
                    ),
                ]
            )
            await session.commit()

        service._acquire_publish_lease = injecting_acquire_publish_lease  # type: ignore[method-assign]

        with pytest.raises(AgentNameAmbiguousError) as excinfo:
            await service.create_agent(
                session,
                CreateAgentRequest(source_snapshot_id=snapshot.id),
                principal_id=DEFAULT_ORG_ID,
            )

        assert [agent["id"] for agent in excinfo.value.agents] == [
            "agt_concurrent_duplicate_1",
            "agt_concurrent_duplicate_2",
        ]
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_version_and_bundle_views_round_trip_for_published_agent() -> None:
    session, engine, object_store = await build_session()
    try:
        archive_bytes = _build_bundle_archive_bytes(
            MANIFEST_YAML,
            b"FROM alpine\n",
            extra_files={"docs/readme.md": b"Hello docs\n"},
        )
        snapshot = await _ingest_snapshot(
            session,
            object_store=object_store,
            archive_bytes=archive_bytes,
        )
        await session.commit()
        service = _build_publishing_service(session, object_store)

        created = await service.create_agent(
            session,
            CreateAgentRequest(
                name="support-agent",
                source_snapshot_id=snapshot.id,
                runtime_metadata=None,
            ),
            principal_id=DEFAULT_ORG_ID,
        )

        versions = await service.list_agent_versions(
            session,
            agent_id=created.agent_id,
            principal_id=DEFAULT_ORG_ID,
        )
        assert [version.id for version in versions.versions] == [created.version_id]
        assert (
            versions.versions[0].archive_sha256
            == hashlib.sha256(archive_bytes).hexdigest()
        )
        assert versions.versions[0].size_bytes == len(archive_bytes)

        detail = await service.get_agent_version(
            session,
            agent_id=created.agent_id,
            version_id=created.version_id,
            principal_id=DEFAULT_ORG_ID,
        )
        assert detail.manifest["name"] == "support-agent"
        assert detail.source_metadata is not None

        tree = await service.list_agent_version_bundle_files(
            session,
            agent_id=created.agent_id,
            version_id=created.version_id,
            principal_id=DEFAULT_ORG_ID,
        )
        assert "docs/readme.md" in {entry.path for entry in tree.files}

        file_view = await service.get_agent_version_bundle_file(
            session,
            agent_id=created.agent_id,
            version_id=created.version_id,
            path=" docs/readme.md ",
            principal_id=DEFAULT_ORG_ID,
        )
        assert file_view.content == "Hello docs\n"
        assert file_view.size_bytes == len(b"Hello docs\n")

        deleted = await service.delete_agent(
            session,
            agent_id=created.agent_id,
            principal_id=DEFAULT_ORG_ID,
        )
        assert deleted.deleted_at is not None
        assert (
            await service.delete_agent(
                session,
                agent_id=created.agent_id,
                principal_id=DEFAULT_ORG_ID,
            )
        ).deleted_at == deleted.deleted_at
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_bundle_file_view_errors_for_missing_large_and_binary_files() -> None:
    service = AgentPublishingService(
        object_store=InMemorySourceSnapshotObjectStore(),
        organization_credential_resolver=SimpleNamespace(),
        prepared_runtime_builder=InMemoryPreparedRuntimeBuilder(),
    )
    version = SimpleNamespace(id="ver_123")

    async def _return_version(*args, **kwargs):  # noqa: ANN002, ANN003
        return SimpleNamespace(id="agt_123"), version

    service._require_accessible_agent_version = _return_version  # type: ignore[method-assign]

    async def _missing_archive(*args, **kwargs):  # noqa: ANN002, ANN003
        return _tar_bytes({"present.txt": b"ok"})

    service._read_version_archive = _missing_archive  # type: ignore[method-assign]
    with pytest.raises(FileNotFoundError, match="missing.txt"):
        await service.get_agent_version_bundle_file(
            SimpleNamespace(),
            agent_id="agt_123",
            version_id="ver_123",
            path="missing.txt",
            principal_id=DEFAULT_ORG_ID,
        )

    async def _large_archive(*args, **kwargs):  # noqa: ANN002, ANN003
        return _tar_bytes(
            {"large.txt": b"x" * (publishing_module.MAX_BUNDLE_FILE_VIEW_BYTES + 1)}
        )

    service._read_version_archive = _large_archive  # type: ignore[method-assign]
    with pytest.raises(ValueError, match="too large"):
        await service.get_agent_version_bundle_file(
            SimpleNamespace(),
            agent_id="agt_123",
            version_id="ver_123",
            path="large.txt",
            principal_id=DEFAULT_ORG_ID,
        )

    async def _binary_archive(*args, **kwargs):  # noqa: ANN002, ANN003
        return _tar_bytes({"binary.txt": b"\xff"})

    service._read_version_archive = _binary_archive  # type: ignore[method-assign]
    with pytest.raises(ValueError, match="UTF-8"):
        await service.get_agent_version_bundle_file(
            SimpleNamespace(),
            agent_id="agt_123",
            version_id="ver_123",
            path="binary.txt",
            principal_id=DEFAULT_ORG_ID,
        )


def test_bundle_archive_helpers_cover_directories_and_invalid_members() -> None:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        directory = tarfile.TarInfo(name="docs")
        directory.type = tarfile.DIRTYPE
        archive.addfile(directory)
        payload = b"hello"
        info = tarfile.TarInfo(name="docs/readme.md")
        info.size = len(payload)
        archive.addfile(info, io.BytesIO(payload))

    members = publishing_module._load_bundle_members(buffer.getvalue())
    entries = publishing_module._build_bundle_tree_entries(members)

    assert members["docs"].type == "directory"
    assert members["docs/readme.md"].type == "file"
    assert [entry.path for entry in entries] == ["docs", "docs/readme.md"]

    for name in ("/absolute.txt", "../escape.txt", "."):
        info = tarfile.TarInfo(name=name)
        info.size = 0
        with pytest.raises(ValueError):
            publishing_module._normalize_archive_member_path(info)

    link = tarfile.TarInfo(name="linked.txt")
    link.type = tarfile.SYMTYPE
    with pytest.raises(ValueError, match="cannot be a link"):
        publishing_module._normalize_archive_member_path(link)

    fifo = tarfile.TarInfo(name="fifo")
    fifo.type = tarfile.FIFOTYPE
    with pytest.raises(ValueError, match="regular file or directory"):
        publishing_module._normalize_archive_member_path(fifo)

    with pytest.raises(ValueError, match="relative file path"):
        publishing_module._normalize_bundle_file_request_path("../escape.txt")


class _FakeCredentialResolver:
    def __init__(
        self,
        *,
        value: object = E2B_CREDENTIAL_VALUE,
        explicit_error: Exception | None = None,
        managed_value: str | None = "managed-e2b",
    ) -> None:
        self.value = value
        self.explicit_error = explicit_error
        self.managed_value = managed_value
        self.one_calls: list[tuple[str, str, bool]] = []
        self.many_calls: list[tuple[str, tuple[str, ...], bool]] = []

    async def resolve_explicit_one(
        self,
        organization_id: str,
        name: str,
        *,
        touch_last_used: bool,
    ) -> object:
        self.one_calls.append((organization_id, name, touch_last_used))
        if self.explicit_error is not None:
            raise self.explicit_error
        return SimpleNamespace(value=self.value)

    async def resolve_explicit_many(
        self,
        organization_id: str,
        names: Sequence[str],
        *,
        touch_last_used: bool,
    ) -> dict[str, object]:
        self.many_calls.append((organization_id, tuple(names), touch_last_used))
        if self.explicit_error is not None:
            raise self.explicit_error
        return {name: SimpleNamespace(value="secret") for name in names}

    def managed_key_for(self, name: str) -> str | None:
        if name == E2B_CREDENTIAL_NAME:
            return self.managed_value
        return None


@pytest.mark.asyncio
async def test_manifest_sandbox_api_key_resolution_error_branches() -> None:
    manifest = _build_manifest()

    value_error_service = AgentPublishingService(
        object_store=InMemorySourceSnapshotObjectStore(),
        organization_credential_resolver=_FakeCredentialResolver(
            explicit_error=ValueError("missing credential")
        ),
        prepared_runtime_builder=InMemoryPreparedRuntimeBuilder(),
    )
    with pytest.raises(PreparedRuntimeBuildError, match="missing credential"):
        await value_error_service._resolve_manifest_sandbox_api_key(
            principal_id=DEFAULT_ORG_ID,
            manifest=manifest,
            touch_last_used=False,
        )

    platform_error_service = AgentPublishingService(
        object_store=InMemorySourceSnapshotObjectStore(),
        organization_credential_resolver=_FakeCredentialResolver(
            explicit_error=RuntimeError("resolver down")
        ),
        prepared_runtime_builder=InMemoryPreparedRuntimeBuilder(),
    )
    with pytest.raises(
        ApplicationPreparedRuntimeBuildPlatformError,
        match="Failed to resolve",
    ):
        await platform_error_service._resolve_manifest_sandbox_api_key(
            principal_id=DEFAULT_ORG_ID,
            manifest=manifest,
            touch_last_used=False,
        )

    blank_service = AgentPublishingService(
        object_store=InMemorySourceSnapshotObjectStore(),
        organization_credential_resolver=_FakeCredentialResolver(value=" "),
        prepared_runtime_builder=InMemoryPreparedRuntimeBuilder(),
    )
    with pytest.raises(
        ApplicationPreparedRuntimeBuildPlatformError,
        match="usable value",
    ):
        await blank_service._resolve_manifest_sandbox_api_key(
            principal_id=DEFAULT_ORG_ID,
            manifest=manifest,
            touch_last_used=False,
        )


@pytest.mark.asyncio
async def test_prepared_runtime_cleanup_success_failure_and_none_paths(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class CleanupBuilder:
        def __init__(self, *, fail: bool = False) -> None:
            self.fail = fail
            self.requests: list[object] = []

        async def build_prepared_runtime(self, request):  # noqa: ANN001
            raise AssertionError("not used")

        async def delete_prepared_runtime(self, request) -> None:  # noqa: ANN001
            self.requests.append(request)
            if self.fail:
                raise RuntimeError("cleanup failed")

    manifest = _build_manifest()
    prepared_runtime = PreparedRuntimeBuildResult(
        provider=ExecutionBackendProvider.E2B,
        prepared_ref="tpl_123",
        metadata_json={"template_id": "tpl_123"},
    )
    builder = CleanupBuilder()
    service = AgentPublishingService(
        object_store=InMemorySourceSnapshotObjectStore(),
        organization_credential_resolver=_FakeCredentialResolver(),
        prepared_runtime_builder=builder,
    )

    await service._cleanup_failed_prepared_runtime(
        principal_id=DEFAULT_ORG_ID,
        version_id="ver_none",
        manifest=manifest,
        prepared_runtime=None,
    )
    await service._cleanup_failed_prepared_runtime(
        principal_id=DEFAULT_ORG_ID,
        version_id="ver_123",
        manifest=manifest,
        prepared_runtime=prepared_runtime,
    )

    assert len(builder.requests) == 1
    assert builder.requests[0].prepared_ref == "tpl_123"

    failing_service = AgentPublishingService(
        object_store=InMemorySourceSnapshotObjectStore(),
        organization_credential_resolver=_FakeCredentialResolver(),
        prepared_runtime_builder=CleanupBuilder(fail=True),
    )
    await failing_service._cleanup_failed_prepared_runtime(
        principal_id=DEFAULT_ORG_ID,
        version_id="ver_fail",
        manifest=manifest,
        prepared_runtime=prepared_runtime,
    )
    assert "publish.prepared_runtime_cleanup_failed" in caplog.text


@pytest.mark.asyncio
async def test_publish_lease_helpers_cover_missing_and_rollback_paths() -> None:
    class MissingLeaseSession:
        async def execute(self, *args, **kwargs):  # noqa: ANN002, ANN003
            return SimpleNamespace(rowcount=0)

        async def commit(self) -> None:
            raise AssertionError("commit should not run")

    with pytest.raises(SourceSnapshotNotFoundError, match="disappeared"):
        await AgentPublishingService._acquire_publish_lease(
            MissingLeaseSession(),
            "src_missing",
        )

    class FailingReleaseSession:
        def __init__(self) -> None:
            self.rolled_back = False

        async def execute(self, *args, **kwargs):  # noqa: ANN002, ANN003
            raise RuntimeError("database down")

        async def commit(self) -> None:
            raise AssertionError("commit should not run")

        async def rollback(self) -> None:
            self.rolled_back = True

    failing = FailingReleaseSession()
    await AgentPublishingService._release_publish_lease(failing, "src_123")
    assert failing.rolled_back is True


@pytest.mark.asyncio
async def test_read_version_archive_uses_version_source_bundle_key() -> None:
    session, engine, object_store = await build_session()
    try:
        archive_bytes = _build_bundle_archive_bytes(MANIFEST_YAML, b"FROM alpine\n")
        snapshot = await _ingest_snapshot(
            session,
            object_store=object_store,
            archive_bytes=archive_bytes,
        )
        legacy_key = "source-snapshots/legacy/location.tar.gz"
        await object_store.write_object(
            bucket=snapshot.bucket,
            object_key=legacy_key,
            content_type="application/gzip",
            payload=archive_bytes,
        )
        await object_store.delete_object(
            bucket=snapshot.bucket,
            object_key=snapshot.object_key,
        )
        service = _build_publishing_service(session, object_store)

        result = await service._read_version_archive(
            session,
            SimpleNamespace(
                id="ver_123",
                source_snapshot_id=snapshot.id,
                source_bundle_key=legacy_key,
            ),
        )

        assert result == archive_bytes
    finally:
        await session.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_read_version_archive_and_active_version_missing_paths() -> None:
    service = AgentPublishingService(
        object_store=InMemorySourceSnapshotObjectStore(),
        organization_credential_resolver=SimpleNamespace(),
        prepared_runtime_builder=InMemoryPreparedRuntimeBuilder(),
    )

    with pytest.raises(RuntimeError, match="missing a source snapshot"):
        await service._read_version_archive(
            SimpleNamespace(get=lambda *args, **kwargs: None),
            SimpleNamespace(id="ver_123", source_snapshot_id=None),
        )

    class EmptySession:
        async def get(self, *args, **kwargs):  # noqa: ANN002, ANN003
            return None

    with pytest.raises(RuntimeError, match="references missing source snapshot"):
        await service._read_version_archive(
            EmptySession(),
            SimpleNamespace(
                id="ver_123",
                source_snapshot_id="src_missing",
                source_bundle_key=None,
            ),
        )

    with pytest.raises(RuntimeError, match="does not have an active version"):
        await service._get_active_version_data(
            EmptySession(),
            SimpleNamespace(id="agt_123", active_version_id=None),
        )

    with pytest.raises(RuntimeError, match="was not found"):
        await service._get_active_version_data(
            EmptySession(),
            SimpleNamespace(id="agt_123", active_version_id="ver_missing"),
        )


@pytest.mark.asyncio
async def test_resolver_fallbacks_and_metadata_helpers() -> None:
    class LegacyResolver:
        def __init__(self) -> None:
            self.one_calls: list[tuple[str, str, bool]] = []
            self.many_calls: list[tuple[str, tuple[str, ...], bool]] = []

        async def resolve_one(
            self,
            organization_id: str,
            name: str,
            *,
            touch_last_used: bool = True,
        ) -> object:
            self.one_calls.append((organization_id, name, touch_last_used))
            return SimpleNamespace(value="secret")

        async def resolve_many(
            self,
            organization_id: str,
            names: Sequence[str],
            *,
            touch_last_used: bool = True,
        ) -> dict[str, object]:
            self.many_calls.append((organization_id, tuple(names), touch_last_used))
            return {name: SimpleNamespace(value="secret") for name in names}

    resolver = LegacyResolver()

    assert await publishing_module._resolve_explicit_one(
        resolver,
        DEFAULT_ORG_ID,
        "SECRET",
        touch_last_used=False,
    ) == SimpleNamespace(value="secret")
    assert await publishing_module._resolve_explicit_many(
        resolver,
        DEFAULT_ORG_ID,
        ["A", "B"],
        touch_last_used=True,
    ) == {
        "A": SimpleNamespace(value="secret"),
        "B": SimpleNamespace(value="secret"),
    }
    assert resolver.one_calls == [(DEFAULT_ORG_ID, "SECRET", False)]
    assert resolver.many_calls == [(DEFAULT_ORG_ID, ("A", "B"), True)]

    manifest = _build_manifest()
    properties = publishing_module._manifest_properties(
        manifest=manifest,
        is_new_agent=False,
        agent_id="agt_123",
    )
    assert properties["agent_id"] == "agt_123"
    assert properties["custom_tool_count"] == 0
    assert publishing_module._sandbox_runtimes(None) is None
    assert (
        publishing_module._sandbox_runtimes(
            SimpleNamespace(runtimes=SimpleNamespace(to_dict=lambda: {}))
        )
        is None
    )
    assert publishing_module._sandbox_runtimes(
        SimpleNamespace(runtimes=SimpleNamespace(to_dict=lambda: {"python": "3.12"}))
    ) == {"python": "3.12"}
    assert (
        publishing_module._merge_manifest_extensions(
            None,
            manifest=SimpleNamespace(extensions=[]),
        )
        == {}
    )
    assert publishing_module._merge_manifest_extensions(
        None,
        manifest=SimpleNamespace(extensions=[SimpleNamespace(name="review")]),
    )["agent_host"]["managed_resources"]["extensions"] == ["review"]
    with pytest.raises(RuntimeError, match="prepared runtime"):
        publishing_module._finalize_runtime_metadata(
            None,
            manifest=manifest,
            system_prompt="hi",
            agents_md=None,
            prepared_runtime=None,
        )


@pytest.mark.asyncio
async def test_publish_lookup_and_manifest_validation_edge_branches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = AgentPublishingService(
        object_store=InMemorySourceSnapshotObjectStore(),
        organization_credential_resolver=_FakeCredentialResolver(),
        prepared_runtime_builder=InMemoryPreparedRuntimeBuilder(),
    )

    class PostgresSession:
        def __init__(self) -> None:
            self.calls: list[tuple[object, object]] = []

        def get_bind(self) -> object:
            return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

        async def execute(self, statement: object, params: object) -> None:
            self.calls.append((statement, params))

    lock_session = PostgresSession()
    await service._lock_agent_name_lookup(
        lock_session,  # type: ignore[arg-type]
        organization_id=DEFAULT_ORG_ID,
        name_normalized="support-agent",
    )
    assert lock_session.calls[0][1] == {
        "lock_key": f"agent-name:{DEFAULT_ORG_ID}:support-agent"
    }

    async def missing_snapshot(*args: object, **kwargs: object) -> object:
        return SimpleNamespace(record=None, exists=False)

    monkeypatch.setattr(
        publishing_module,
        "lookup_source_snapshot_for_principal",
        missing_snapshot,
    )
    with pytest.raises(SourceSnapshotNotFoundError):
        await service._require_ready_snapshot(
            SimpleNamespace(),
            "src_missing",
            principal_id=DEFAULT_ORG_ID,
        )

    async def inaccessible_snapshot(*args: object, **kwargs: object) -> object:
        return SimpleNamespace(record=None, exists=True)

    monkeypatch.setattr(
        publishing_module,
        "lookup_source_snapshot_for_principal",
        inaccessible_snapshot,
    )
    with pytest.raises(SourceSnapshotAccessError):
        await service._require_ready_snapshot(
            SimpleNamespace(),
            "src_private",
            principal_id=DEFAULT_ORG_ID,
        )

    async def pending_snapshot(*args: object, **kwargs: object) -> object:
        return SimpleNamespace(
            record=SimpleNamespace(status=SourceSnapshotStatus.PENDING_UPLOAD),
            exists=True,
        )

    monkeypatch.setattr(
        publishing_module,
        "lookup_source_snapshot_for_principal",
        pending_snapshot,
    )
    with pytest.raises(SourceSnapshotNotReadyError):
        await service._require_ready_snapshot(
            SimpleNamespace(),
            "src_pending",
            principal_id=DEFAULT_ORG_ID,
        )

    missing_llm_manifest = SimpleNamespace(llm=None, sandbox=None)
    with pytest.raises(ManifestValidationError, match="manifest.llm"):
        await service._validate_manifest_credentials(
            principal_id=DEFAULT_ORG_ID,
            manifest=missing_llm_manifest,  # type: ignore[arg-type]
        )

    no_explicit_names_manifest = SimpleNamespace(
        llm=SimpleNamespace(
            options={
                "default": SimpleNamespace(
                    api_key_secret=None,
                    base_url="https://llm.example.test/v1",
                    provider="openai",
                    model="gpt-5.5",
                )
            }
        ),
        sandbox=None,
    )
    await service._validate_manifest_credentials(
        principal_id=DEFAULT_ORG_ID,
        manifest=no_explicit_names_manifest,  # type: ignore[arg-type]
    )

    direct_llm_without_credentials = SimpleNamespace(
        llm=SimpleNamespace(
            options={
                "default": SimpleNamespace(
                    api_key_secret=None,
                    base_url=None,
                    provider="openai",
                    model="gpt-5.5",
                )
            }
        ),
        sandbox=SimpleNamespace(
            provider=ExecutionBackendProvider.E2B,
            provider_api_key_secret=E2B_CREDENTIAL_NAME,
            secrets=(),
        ),
    )
    with pytest.raises(ManifestValidationError, match="managed OpenAI"):
        await service._validate_manifest_credentials(
            principal_id=DEFAULT_ORG_ID,
            manifest=direct_llm_without_credentials,  # type: ignore[arg-type]
        )
    await service._validate_manifest_credentials(
        principal_id=DEFAULT_ORG_ID,
        manifest=direct_llm_without_credentials,  # type: ignore[arg-type]
        model_backend=router_model_backend("rtr_123"),
    )

    no_managed_key_service = AgentPublishingService(
        object_store=InMemorySourceSnapshotObjectStore(),
        organization_credential_resolver=_FakeCredentialResolver(managed_value=None),
        prepared_runtime_builder=InMemoryPreparedRuntimeBuilder(),
    )
    with pytest.raises(ManifestValidationError, match="missing managed"):
        no_managed_key_service._require_managed_key("E2B_API_KEY", "missing managed")
    with pytest.raises(PreparedRuntimeBuildError, match="managed E2B"):
        await no_managed_key_service._resolve_manifest_sandbox_api_key(
            principal_id=DEFAULT_ORG_ID,
            manifest=SimpleNamespace(sandbox=None),  # type: ignore[arg-type]
            touch_last_used=False,
        )
    assert (
        await service._resolve_manifest_sandbox_api_key(
            principal_id=DEFAULT_ORG_ID,
            manifest=SimpleNamespace(sandbox=None),  # type: ignore[arg-type]
            touch_last_used=False,
        )
        == "managed-e2b"
    )


@pytest.mark.asyncio
async def test_agent_access_version_and_metadata_edge_branches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def inaccessible_agent(*args: object, **kwargs: object) -> object:
        return SimpleNamespace(record=None, exists=True)

    monkeypatch.setattr(
        publishing_module,
        "lookup_agent_for_principal",
        inaccessible_agent,
    )
    with pytest.raises(AgentAccessError):
        await AgentPublishingService._require_publishable_agent(
            SimpleNamespace(),
            "agt_private",
            principal_id=DEFAULT_ORG_ID,
        )

    async def missing_agent(*args: object, **kwargs: object) -> object:
        return SimpleNamespace(record=None, exists=False)

    monkeypatch.setattr(publishing_module, "lookup_agent_for_principal", missing_agent)
    with pytest.raises(AgentNotFoundError):
        await AgentPublishingService._require_publishable_agent(
            SimpleNamespace(),
            "agt_missing",
            principal_id=DEFAULT_ORG_ID,
        )

    async def found_agent(*args: object, **kwargs: object) -> object:
        return SimpleNamespace(record=SimpleNamespace(id="agt_123"), exists=True)

    class MissingVersionSession:
        async def get(self, *args: object, **kwargs: object) -> None:
            return None

    monkeypatch.setattr(publishing_module, "lookup_agent_for_principal", found_agent)
    service = AgentPublishingService(
        object_store=InMemorySourceSnapshotObjectStore(),
        organization_credential_resolver=_FakeCredentialResolver(),
        prepared_runtime_builder=InMemoryPreparedRuntimeBuilder(),
    )
    with pytest.raises(AgentNotFoundError, match="Unknown version"):
        await service._require_accessible_agent_version(
            MissingVersionSession(),  # type: ignore[arg-type]
            agent_id="agt_123",
            version_id="ver_missing",
            principal_id=DEFAULT_ORG_ID,
        )

    with pytest.raises(ManifestValidationError, match="Agent name is required"):
        publishing_module._resolve_agent_name(
            None,
            SimpleNamespace(name=" "),  # type: ignore[arg-type]
        )


def test_manifest_metadata_helpers_cover_duplicate_and_agents_md_paths() -> None:
    manifest = AgentManifest(
        name="support-agent",
        harness=ManifestHarness(kind="pi", protocol="dari-runtime-v1"),
        built_in_tools=(
            BuiltInTool(name="read", execution_mode="main"),
            BuiltInTool(name="read", execution_mode="main"),
        ),
    )
    merged = _merge_manifest_tool_profile(None, manifest=manifest)
    assert merged["agent_host"]["managed_resources"]["tool_profile"] == {
        "builtin_tools": ["read"]
    }

    prepared_runtime = PreparedRuntimeBuildResult(
        provider=ExecutionBackendProvider.E2B,
        prepared_ref="tpl_123",
        metadata_json={"template_id": "tpl_123"},
    )
    finalized = publishing_module._finalize_runtime_metadata(
        None,
        manifest=_build_manifest(),
        system_prompt="System",
        agents_md="# Agents\n",
        prepared_runtime=prepared_runtime,
    )
    managed = finalized["agent_host"]["managed_resources"]
    assert managed["agents_md"] == "# Agents\n"
    assert managed["system_prompt"] == "System"
