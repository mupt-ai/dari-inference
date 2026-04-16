from __future__ import annotations

import io
import json
import tarfile
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from agent_host.contracts import PreparedSessionExecution
from agent_host.db import (
    Agent,
    ExecutionBackend,
    Organization,
    PreparedRuntimeRef,
    Session,
    SessionSandbox,
    StorageBinding,
    SourceSnapshot,
    User,
    Version,
    metadata,
)
from agent_host.domain import (
    ArchiveFormat,
    ExecutionBackendProvider,
    ExecutionBackendStatus,
    SessionSandboxStatus,
    SessionStatus,
    SourceSnapshotOrigin,
    SourceSnapshotStatus,
    StorageBindingProvider,
    StorageProvider,
)
from agent_host.execution import (
    InMemoryObjectStore,
    LocalSessionSandboxBackend,
    SessionSandboxBackendRegistry,
    SessionSandboxManager,
)
from agent_host.execution.backends import ResolvedExecutionBackend
from agent_host.execution.execution_backend_runtime_configs import (
    ResolvedE2BExecutionBackendConfig,
)
import agent_host.execution.e2b.session_backend as e2b_session_backend_module
from agent_host.execution.e2b.session_backend import (
    E2BSessionSandboxBackend,
    _resolve_e2b_launch_ref,
)
from agent_host.execution.sandboxes.sessions import (
    PreparedRuntimeDescriptor,
    SessionSandboxProvisionRequest,
    _build_gcsfuse_mount_script,
)


class FakeExecutionBackendResolver:
    def __init__(self, backend: ResolvedExecutionBackend) -> None:
        self._backend = backend
        self.requested_ids: list[str] = []

    async def resolve_backend(
        self, execution_backend_id: str
    ) -> ResolvedExecutionBackend:
        self.requested_ids.append(execution_backend_id)
        return self._backend


class FakeOrganizationCredentialResolver:
    def __init__(self, values: dict[str, str] | None = None) -> None:
        self._values = {} if values is None else dict(values)
        self.calls: list[tuple[str, str, bool]] = []

    async def resolve_one(
        self,
        organization_id: str,
        name: str,
        *,
        touch_last_used: bool = True,
    ) -> SimpleNamespace:
        self.calls.append((organization_id, name, touch_last_used))
        return SimpleNamespace(value=self._values[name])


def _build_stored_manifest_json(
    *,
    sandbox: dict[str, str] | None = None,
) -> dict[str, object]:
    manifest_json: dict[str, object] = {
        "name": "support-agent",
        "harness": "pi",
        "instructions": {"system": "prompts/system.md"},
        "runtime": {"dockerfile": "Dockerfile"},
        "built_in_tools": [],
        "custom_tools": [],
    }
    if sandbox is not None:
        manifest_json["sandbox"] = dict(sandbox)
    return manifest_json


@pytest.fixture
async def session_factory() -> async_sessionmaker[AsyncSession]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)

    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        yield factory
    finally:
        await engine.dispose()


async def _seed_context(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    object_store: InMemoryObjectStore,
    include_prepared_runtime: bool = True,
    execution_backend_id: str | None = "execb_123",
    manifest_sandbox: dict[str, str] | None = None,
    session_storage_binding_id: str | None = None,
) -> dict[str, str]:
    source_bundle_key = "source-snapshots/src_123/source.tar.gz"
    archive_bytes = _build_bundle_archive_bytes(
        {
            "dari.yml": b"name: support-agent\nharness: pi\n",
            "bundle.txt": b"hello from bundle\n",
        }
    )
    await object_store.write_object(
        bucket="source-bucket",
        object_key=source_bundle_key,
        content_type="application/gzip",
        payload=archive_bytes,
    )
    runtime_metadata_json: dict[str, object] = {
        "agent_host": {"execution_backend": "sandbox"}
    }
    if (
        include_prepared_runtime
        and execution_backend_id is None
        and manifest_sandbox is not None
    ):
        runtime_metadata_json["agent_host"] = {
            "execution_backend": "sandbox",
            "manifest_sandbox_prepared_runtime": {
                "provider": "e2b",
                "template_id": "tpl_manifest",
            },
        }

    async with session_factory() as session:
        user = User(
            id="usr_123",
            supabase_user_id="sup_usr_123",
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
        source_snapshot = SourceSnapshot(
            id="src_123",
            organization_id=organization.id,
            status=SourceSnapshotStatus.READY,
            storage_provider=StorageProvider.GCS,
            bucket="source-bucket",
            object_key=source_bundle_key,
            archive_format=ArchiveFormat.TAR_GZ,
            size_bytes=len(archive_bytes),
            archive_sha256="sha256-source",
            origin=SourceSnapshotOrigin.LOCAL_CLI,
            metadata_json=None,
            created_by_api_key_id=None,
            uploaded_at=datetime.now(tz=UTC),
            verified_at=datetime.now(tz=UTC),
        )
        version = Version(
            id="ver_123",
            agent_id=agent.id,
            source_snapshot_id=source_snapshot.id,
            manifest_json=_build_stored_manifest_json(sandbox=manifest_sandbox),
            source_bundle_key=source_bundle_key,
            source_metadata=None,
            runtime_metadata_json=runtime_metadata_json,
            runtime_image_ref="us-central1-docker.pkg.dev/test-project/agent-host/ver_123@sha256:abc",
            runtime_image_digest="sha256:abc",
            execution_backend_id=execution_backend_id,
            created_by_api_key_id=None,
        )
        session_record = Session(
            id="sess_123",
            organization_id=organization.id,
            agent_id=agent.id,
            version_id=version.id,
            storage_binding_id=session_storage_binding_id,
            status=SessionStatus.IDLE.value,
            last_message_id=None,
            last_message_status=None,
        )
        agent.active_version_id = version.id
        session.add_all(
            [
                user,
                organization,
                agent,
                source_snapshot,
                version,
                session_record,
            ]
        )
        if execution_backend_id is not None:
            session.add(
                ExecutionBackend(
                    id=execution_backend_id,
                    organization_id=organization.id,
                    name="Primary E2B",
                    provider=ExecutionBackendProvider.E2B,
                    status=ExecutionBackendStatus.READY,
                    status_reason=None,
                    ciphertext="unused",
                    kms_key_name="test-kms://local",
                    config_fingerprint="fingerprint",
                    created_by_user_id=user.id,
                    updated_by_user_id=user.id,
                )
            )
        if include_prepared_runtime and execution_backend_id is not None:
            session.add(
                PreparedRuntimeRef(
                    id="prrt_123",
                    version_id=version.id,
                    execution_backend_id=execution_backend_id,
                    provider=ExecutionBackendProvider.E2B,
                    runtime_image_ref=version.runtime_image_ref,
                    prepared_ref="dari-ver-123",
                    metadata_json={
                        "template_id": "tpl_123",
                        "build_id": "bld_123",
                    },
                )
            )
        if session_storage_binding_id is not None:
            now = datetime.now(tz=UTC)
            session.add(
                StorageBinding(
                    id=session_storage_binding_id,
                    organization_id=organization.id,
                    provider=StorageBindingProvider.GCS,
                    bucket="customer-bucket",
                    base_prefix="customers/acme",
                    service_account_key_credential_name="GCS_SA_JSON",
                    created_by_user_id=user.id,
                    updated_by_user_id=user.id,
                    created_at=now,
                    updated_at=now,
                    deleted_at=None,
                )
            )
        await session.commit()

    return {
        "session_id": "sess_123",
        "message_id": "msg_123",
        "version_id": "ver_123",
        "execution_backend_id": execution_backend_id or "",
        "prepared_runtime_ref_id": "prrt_123",
        "source_bundle_key": source_bundle_key,
    }


def _build_manager(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    object_store: InMemoryObjectStore,
    backend_resolver: FakeExecutionBackendResolver,
    credential_resolver: FakeOrganizationCredentialResolver | None = None,
) -> SessionSandboxManager:
    return SessionSandboxManager(
        session_factory,
        object_store=object_store,
        source_snapshot_bucket="source-bucket",
        backend_resolver=backend_resolver,
        credential_resolver=(
            FakeOrganizationCredentialResolver({"E2B_API_KEY": "manifest-e2b-key"})
            if credential_resolver is None
            else credential_resolver
        ),
        backend_registry=SessionSandboxBackendRegistry(
            {ExecutionBackendProvider.E2B: LocalSessionSandboxBackend()}
        ),
    )


def _build_prepared_execution(
    *,
    execution_backend_id: str | None = "execb_123",
    message_parts: list[dict[str, object]] | None = None,
    session_sandbox_id: str | None = None,
) -> PreparedSessionExecution:
    return PreparedSessionExecution(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        version_id="ver_123",
        manifest_json=_build_stored_manifest_json(),
        message_parts=(
            [{"type": "text", "text": "hello"}]
            if message_parts is None
            else message_parts
        ),
        version_runtime_metadata_json={"agent_host": {"execution_backend": "sandbox"}},
        execution_backend_id=execution_backend_id,
        session_sandbox_id=session_sandbox_id,
    )


def _build_gcs_service_account_key_json() -> str:
    return json.dumps(
        {
            "type": "service_account",
            "project_id": "customer-project",
            "private_key_id": "key-id",
            "private_key": "-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----\n",
            "client_email": "sandbox-mounter@customer-project.iam.gserviceaccount.com",
            "client_id": "1234567890",
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    )


class TrackingRuntimeSandbox:
    sandbox_id = "sandbox_tracking_123"
    backend_name = "tracking"
    bundle_root = "/bundle"
    workspace_root = "/workspace"

    def __init__(self) -> None:
        self.make_dir_calls: list[str] = []
        self.write_file_calls: list[tuple[str, bytes | str]] = []
        self.commands: list[
            tuple[tuple[str, ...], dict[str, str], float, str | None]
        ] = []

    async def run_command(
        self,
        *,
        command,
        envs,
        timeout_seconds,
        stdin_text=None,
    ):
        normalized_command = tuple(command)
        self.commands.append(
            (normalized_command, dict(envs), timeout_seconds, stdin_text)
        )
        return SimpleNamespace(exit_code=0, stdout="", stderr="", error=None)

    async def path_exists(self, path: str) -> bool:
        return False

    async def make_dir(self, path: str) -> bool:
        self.make_dir_calls.append(path)
        return True

    async def read_file(self, path: str) -> bytes:
        raise FileNotFoundError(path)

    async def write_file(self, path: str, data: bytes | str) -> None:
        self.write_file_calls.append((path, data))

    async def pause(self) -> None:
        return None

    async def close(self) -> None:
        return None


def test_resolve_e2b_launch_ref_uses_build_qualified_prepared_ref() -> None:
    prepared_runtime = PreparedRuntimeDescriptor(
        id="prrt_123",
        execution_backend_id="execb_123",
        provider=ExecutionBackendProvider.E2B,
        prepared_ref="dari-123-456",
        template_id=None,
        metadata_json={"template_id": "tpl_123", "build_id": "bld_123"},
    )

    assert (
        _resolve_e2b_launch_ref(
            prepared_runtime=prepared_runtime,
            fallback_template="fallback-template",
        )
        == "dari-123-456:bld_123"
    )


def test_resolve_e2b_launch_ref_uses_manifest_template_id() -> None:
    prepared_runtime = PreparedRuntimeDescriptor(
        id=None,
        execution_backend_id=None,
        provider=ExecutionBackendProvider.E2B,
        prepared_ref=None,
        template_id="tpl_manifest",
        metadata_json={"template_id": "tpl_manifest"},
    )

    assert (
        _resolve_e2b_launch_ref(
            prepared_runtime=prepared_runtime,
            fallback_template="fallback-template",
        )
        == "tpl_manifest"
    )


@pytest.mark.asyncio
async def test_acquire_for_prepared_execution_provisions_session_sandbox(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    object_store = InMemoryObjectStore()
    seeded = await _seed_context(
        session_factory,
        object_store=object_store,
        include_prepared_runtime=False,
    )
    backend_resolver = FakeExecutionBackendResolver(
        ResolvedExecutionBackend(
            id="execb_123",
            provider=ExecutionBackendProvider.E2B,
            config=ResolvedE2BExecutionBackendConfig(api_key="test-key"),
        )
    )
    manager = _build_manager(
        session_factory,
        object_store=object_store,
        backend_resolver=backend_resolver,
    )

    acquired = await manager.acquire_for_prepared_execution(
        _build_prepared_execution(),
        runtime_environment={"OPENAI_API_KEY": "sk-test"},
    )

    assert acquired.provisioned is True
    assert (
        Path(acquired.sandbox.bundle_root, "bundle.txt").read_text()
        == "hello from bundle\n"
    )
    assert backend_resolver.requested_ids == ["execb_123"]

    async with session_factory() as session:
        record = await session.get(SessionSandbox, acquired.session_sandbox_id)

    assert record is not None
    assert record.session_id == seeded["session_id"]
    assert record.version_id == seeded["version_id"]
    assert record.execution_backend_id == seeded["execution_backend_id"]
    assert record.prepared_runtime_ref_id is None
    assert record.provider is ExecutionBackendProvider.E2B
    assert record.status is SessionSandboxStatus.ACTIVE
    assert record.provider_handle_json is not None
    assert record.metadata_json == {
        "source_bundle_bucket": "source-bucket",
        "source_bundle_key": seeded["source_bundle_key"],
        "source_bundle_sha256": "sha256-source",
    }


@pytest.mark.asyncio
async def test_acquire_for_prepared_execution_uses_manifest_sandbox_when_backend_id_is_missing(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    object_store = InMemoryObjectStore()
    await _seed_context(
        session_factory,
        object_store=object_store,
        include_prepared_runtime=False,
        execution_backend_id=None,
        manifest_sandbox={
            "provider": "e2b",
            "provider_api_key_secret": "E2B_API_KEY",
        },
    )
    backend_resolver = FakeExecutionBackendResolver(
        ResolvedExecutionBackend(
            id="execb_unused",
            provider=ExecutionBackendProvider.E2B,
            config=ResolvedE2BExecutionBackendConfig(api_key="test-key"),
        )
    )
    manager = _build_manager(
        session_factory,
        object_store=object_store,
        backend_resolver=backend_resolver,
    )

    acquired = await manager.acquire_for_prepared_execution(
        _build_prepared_execution(execution_backend_id=None),
        runtime_environment={},
    )

    assert acquired.provisioned is True
    assert backend_resolver.requested_ids == []

    async with session_factory() as session:
        record = await session.get(SessionSandbox, acquired.session_sandbox_id)

    assert record is not None
    assert record.execution_backend_id is None
    assert record.provider is ExecutionBackendProvider.E2B


@pytest.mark.asyncio
async def test_acquire_for_prepared_execution_uses_manifest_prepared_runtime_metadata(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    object_store = InMemoryObjectStore()
    await _seed_context(
        session_factory,
        object_store=object_store,
        include_prepared_runtime=True,
        execution_backend_id=None,
        manifest_sandbox={
            "provider": "e2b",
            "provider_api_key_secret": "E2B_API_KEY",
        },
    )
    manager = _build_manager(
        session_factory,
        object_store=object_store,
        backend_resolver=FakeExecutionBackendResolver(
            ResolvedExecutionBackend(
                id="execb_unused",
                provider=ExecutionBackendProvider.E2B,
                config=ResolvedE2BExecutionBackendConfig(api_key="test-key"),
            )
        ),
    )
    materialize_calls: list[tuple[str, str]] = []

    async def track_materialization(
        *,
        sandbox,  # noqa: ANN001
        source_bundle_bucket: str,
        source_bundle_key: str,
    ) -> None:
        materialize_calls.append((source_bundle_bucket, source_bundle_key))

    manager._materialize_source_bundle = track_materialization  # type: ignore[method-assign]

    acquired = await manager.acquire_for_prepared_execution(
        _build_prepared_execution(execution_backend_id=None),
        runtime_environment={},
    )

    assert acquired.provisioned is True
    assert materialize_calls == []

    async with session_factory() as session:
        record = await session.get(SessionSandbox, acquired.session_sandbox_id)

    assert record is not None
    assert record.execution_backend_id is None
    assert record.prepared_runtime_ref_id is None


@pytest.mark.asyncio
async def test_acquire_for_prepared_execution_skips_bundle_materialization_when_prepared_runtime_present(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    object_store = InMemoryObjectStore()
    seeded = await _seed_context(session_factory, object_store=object_store)
    manager = _build_manager(
        session_factory,
        object_store=object_store,
        backend_resolver=FakeExecutionBackendResolver(
            ResolvedExecutionBackend(
                id="execb_123",
                provider=ExecutionBackendProvider.E2B,
                config=ResolvedE2BExecutionBackendConfig(api_key="test-key"),
            )
        ),
    )
    materialize_calls: list[tuple[str, str]] = []

    async def track_materialization(
        *,
        sandbox,  # noqa: ANN001
        source_bundle_bucket: str,
        source_bundle_key: str,
    ) -> None:
        materialize_calls.append((source_bundle_bucket, source_bundle_key))

    manager._materialize_source_bundle = track_materialization  # type: ignore[method-assign]

    acquired = await manager.acquire_for_prepared_execution(
        _build_prepared_execution(),
        runtime_environment={},
    )

    assert acquired.provisioned is True
    assert materialize_calls == []

    async with session_factory() as session:
        record = await session.get(SessionSandbox, acquired.session_sandbox_id)

    assert record is not None
    assert record.prepared_runtime_ref_id == seeded["prepared_runtime_ref_id"]


@pytest.mark.asyncio
async def test_acquire_for_prepared_execution_materializes_uploaded_attachments(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    object_store = InMemoryObjectStore()
    await _seed_context(
        session_factory,
        object_store=object_store,
        include_prepared_runtime=False,
    )
    await object_store.write_object(
        bucket="files-bucket",
        object_key="files/file_123",
        content_type="text/plain",
        payload=b"hello from upload",
    )
    await object_store.write_object(
        bucket="files-bucket",
        object_key="files/file_img",
        content_type="image/png",
        payload=b"\x89PNG\r\n\x1a\nfake",
    )
    manager = _build_manager(
        session_factory,
        object_store=object_store,
        backend_resolver=FakeExecutionBackendResolver(
            ResolvedExecutionBackend(
                id="execb_123",
                provider=ExecutionBackendProvider.E2B,
                config=ResolvedE2BExecutionBackendConfig(api_key="test-key"),
            )
        ),
    )

    acquired = await manager.acquire_for_prepared_execution(
        _build_prepared_execution(
            message_parts=[
                {
                    "type": "file",
                    "file_id": "file_123",
                    "bucket": "files-bucket",
                    "storage_key": "files/file_123",
                    "workspace_path": ".dari/uploads/file_123/notes.txt",
                },
                {
                    "type": "image",
                    "file_id": "file_img",
                    "bucket": "files-bucket",
                    "storage_key": "files/file_img",
                    "workspace_path": ".dari/uploads/file_img/diagram.png",
                    "mimeType": "image/png",
                    "data": "ignored-for-materialization",
                },
            ]
        ),
        runtime_environment={},
    )

    assert (
        Path(
            acquired.sandbox.workspace_root,
            ".dari",
            "uploads",
            "file_123",
            "notes.txt",
        ).read_bytes()
        == b"hello from upload"
    )
    assert (
        Path(
            acquired.sandbox.workspace_root,
            ".dari",
            "uploads",
            "file_img",
            "diagram.png",
        ).read_bytes()
        == b"\x89PNG\r\n\x1a\nfake"
    )


@pytest.mark.asyncio
async def test_acquire_for_prepared_execution_rematerializes_attachments_on_reused_sandbox(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    object_store = InMemoryObjectStore()
    await _seed_context(
        session_factory,
        object_store=object_store,
        include_prepared_runtime=False,
    )
    await object_store.write_object(
        bucket="files-bucket",
        object_key="files/file_123",
        content_type="text/plain",
        payload=b"first version",
    )
    manager = _build_manager(
        session_factory,
        object_store=object_store,
        backend_resolver=FakeExecutionBackendResolver(
            ResolvedExecutionBackend(
                id="execb_123",
                provider=ExecutionBackendProvider.E2B,
                config=ResolvedE2BExecutionBackendConfig(api_key="test-key"),
            )
        ),
    )
    first_prepared = _build_prepared_execution(
        message_parts=[
            {
                "type": "file",
                "file_id": "file_123",
                "bucket": "files-bucket",
                "storage_key": "files/file_123",
                "workspace_path": ".dari/uploads/file_123/notes.txt",
            }
        ]
    )

    first = await manager.acquire_for_prepared_execution(
        first_prepared,
        runtime_environment={},
    )
    attachment_path = Path(
        first.sandbox.workspace_root,
        ".dari",
        "uploads",
        "file_123",
        "notes.txt",
    )
    assert attachment_path.read_bytes() == b"first version"

    await object_store.write_object(
        bucket="files-bucket",
        object_key="files/file_123",
        content_type="text/plain",
        payload=b"second version",
    )

    second = await manager.acquire_for_prepared_execution(
        _build_prepared_execution(
            message_parts=first_prepared.message_parts,
            session_sandbox_id=first.session_sandbox_id,
        ),
        runtime_environment={},
    )

    assert second.provisioned is False
    assert attachment_path.read_bytes() == b"second version"


@pytest.mark.asyncio
async def test_acquire_existing_session_sandbox_reuses_active_handle(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    object_store = InMemoryObjectStore()
    await _seed_context(session_factory, object_store=object_store)
    manager = _build_manager(
        session_factory,
        object_store=object_store,
        backend_resolver=FakeExecutionBackendResolver(
            ResolvedExecutionBackend(
                id="execb_123",
                provider=ExecutionBackendProvider.E2B,
                config=ResolvedE2BExecutionBackendConfig(api_key="test-key"),
            )
        ),
    )
    first = await manager.acquire_for_prepared_execution(
        _build_prepared_execution(),
        runtime_environment={},
    )

    reopened = await manager.acquire_existing_session_sandbox(
        session_sandbox_id=first.session_sandbox_id,
        session_id="sess_123",
        message_id="msg_456",
        attempt=2,
        runtime_environment={},
    )

    assert reopened.session_sandbox_id == first.session_sandbox_id
    assert reopened.provisioned is False
    assert reopened.sandbox.sandbox_id == first.sandbox.sandbox_id


@pytest.mark.asyncio
async def test_acquire_existing_manifest_session_sandbox_keeps_null_execution_backend_id(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    object_store = InMemoryObjectStore()
    await _seed_context(
        session_factory,
        object_store=object_store,
        include_prepared_runtime=True,
        execution_backend_id=None,
        manifest_sandbox={
            "provider": "e2b",
            "provider_api_key_secret": "E2B_API_KEY",
        },
    )
    manager = _build_manager(
        session_factory,
        object_store=object_store,
        backend_resolver=FakeExecutionBackendResolver(
            ResolvedExecutionBackend(
                id="execb_unused",
                provider=ExecutionBackendProvider.E2B,
                config=ResolvedE2BExecutionBackendConfig(api_key="test-key"),
            )
        ),
    )
    first = await manager.acquire_for_prepared_execution(
        _build_prepared_execution(execution_backend_id=None),
        runtime_environment={},
    )

    reopened = await manager.acquire_existing_session_sandbox(
        session_sandbox_id=first.session_sandbox_id,
        session_id="sess_123",
        message_id="msg_456",
        attempt=2,
        runtime_environment={},
    )

    assert reopened.session_sandbox_id == first.session_sandbox_id

    async with session_factory() as session:
        record = await session.get(SessionSandbox, first.session_sandbox_id)

    assert record is not None
    assert record.execution_backend_id is None
    assert record.prepared_runtime_ref_id is None


@pytest.mark.asyncio
async def test_acquire_existing_session_sandbox_reprovisions_when_reconnect_fails(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    object_store = InMemoryObjectStore()
    await _seed_context(
        session_factory,
        object_store=object_store,
        include_prepared_runtime=False,
    )
    manager = _build_manager(
        session_factory,
        object_store=object_store,
        backend_resolver=FakeExecutionBackendResolver(
            ResolvedExecutionBackend(
                id="execb_123",
                provider=ExecutionBackendProvider.E2B,
                config=ResolvedE2BExecutionBackendConfig(api_key="test-key"),
            )
        ),
    )
    first = await manager.acquire_for_prepared_execution(
        _build_prepared_execution(),
        runtime_environment={},
    )
    original_sandbox_id = first.sandbox.sandbox_id
    await first.sandbox.close()

    reprovisioned = await manager.acquire_existing_session_sandbox(
        session_sandbox_id=first.session_sandbox_id,
        session_id="sess_123",
        message_id="msg_456",
        attempt=2,
        runtime_environment={},
    )

    assert reprovisioned.session_sandbox_id == first.session_sandbox_id
    assert reprovisioned.provisioned is True
    assert reprovisioned.sandbox.sandbox_id != original_sandbox_id
    assert (
        Path(reprovisioned.sandbox.bundle_root, "bundle.txt").read_text()
        == "hello from bundle\n"
    )

    async with session_factory() as session:
        record = await session.get(SessionSandbox, first.session_sandbox_id)

    assert record is not None
    assert record.status is SessionSandboxStatus.ACTIVE
    assert record.provider_handle_json == {
        "sandbox_id": reprovisioned.sandbox.sandbox_id,
        "backend_name": "local",
    }


@pytest.mark.asyncio
async def test_mount_storage_binding_writes_key_and_runs_gcsfuse_command(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    object_store = InMemoryObjectStore()
    credential_resolver = FakeOrganizationCredentialResolver(
        {"GCS_SA_JSON": _build_gcs_service_account_key_json()}
    )
    manager = _build_manager(
        session_factory,
        object_store=object_store,
        backend_resolver=FakeExecutionBackendResolver(
            ResolvedExecutionBackend(
                id="execb_123",
                provider=ExecutionBackendProvider.E2B,
                config=ResolvedE2BExecutionBackendConfig(api_key="test-key"),
            )
        ),
        credential_resolver=credential_resolver,
    )
    sandbox = TrackingRuntimeSandbox()
    binding = StorageBinding(
        id="stb_123",
        organization_id="org_123",
        provider=StorageBindingProvider.GCS,
        bucket="customer-bucket",
        base_prefix="customers/acme",
        service_account_key_credential_name="GCS_SA_JSON",
        created_by_user_id="usr_123",
        updated_by_user_id="usr_123",
        created_at=datetime.now(tz=UTC),
        updated_at=datetime.now(tz=UTC),
        deleted_at=None,
    )

    await manager._mount_storage_binding(
        sandbox=sandbox,
        organization_id="org_123",
        session_id="sess_123",
        storage_binding=binding,
    )

    assert credential_resolver.calls == [("org_123", "GCS_SA_JSON", True)]
    assert sandbox.make_dir_calls == [
        "/tmp/dari-gcsfuse/stb_123",
        "/workspace/customer",
    ]
    assert sandbox.write_file_calls[0][0] == "/tmp/dari-gcsfuse/stb_123/key.json"
    assert json.loads(str(sandbox.write_file_calls[0][1]))["client_email"] == (
        "sandbox-mounter@customer-project.iam.gserviceaccount.com"
    )
    assert sandbox.commands[0][0][0:2] == ("sh", "-c")
    mount_script = sandbox.commands[0][0][2]
    assert "run_as_root gcsfuse" in mount_script
    assert 'if [ "$(id -u)" -eq 0 ]; then' in mount_script
    assert 'sudo -n "$@"' in mount_script
    assert "--only-dir customers/acme/sessions/sess_123" in mount_script
    assert "customer-bucket" in mount_script
    assert "MOUNT_TARGET=/workspace/customer" in mount_script
    assert sandbox.commands[1][0] == (
        "sh",
        "-c",
        "rm -f /tmp/dari-gcsfuse/stb_123/key.json",
    )


def test_build_gcsfuse_mount_script_supports_root_without_sudo() -> None:
    script = _build_gcsfuse_mount_script(
        bucket="customer-bucket",
        only_dir="customers/acme/sessions/sess_123",
        key_directory="/tmp/dari-gcsfuse/stb_123",
        key_path="/tmp/dari-gcsfuse/stb_123/key.json",
        mount_target="/workspace/customer",
    )

    assert "sudo is required to mount gcsfuse inside the sandbox." not in script
    assert 'if [ "$(id -u)" -eq 0 ]; then' in script
    assert 'sudo -n "$@"' in script
    assert 'run_as_root fusermount -u "$MOUNT_TARGET"' in script
    assert "run_as_root gcsfuse \\" in script


@pytest.mark.asyncio
async def test_acquire_session_sandbox_mounts_storage_binding_on_provision_and_reconnect(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    object_store = InMemoryObjectStore()
    await _seed_context(
        session_factory,
        object_store=object_store,
        session_storage_binding_id="stb_123",
    )
    manager = _build_manager(
        session_factory,
        object_store=object_store,
        backend_resolver=FakeExecutionBackendResolver(
            ResolvedExecutionBackend(
                id="execb_123",
                provider=ExecutionBackendProvider.E2B,
                config=ResolvedE2BExecutionBackendConfig(api_key="test-key"),
            )
        ),
        credential_resolver=FakeOrganizationCredentialResolver(
            {"GCS_SA_JSON": _build_gcs_service_account_key_json()}
        ),
    )
    mount_calls: list[tuple[str, str, str | None]] = []

    async def track_mount(
        *,
        sandbox,  # noqa: ANN001
        organization_id: str,
        session_id: str,
        storage_binding: StorageBinding | None,
    ) -> None:
        del sandbox
        mount_calls.append(
            (
                organization_id,
                session_id,
                None if storage_binding is None else storage_binding.id,
            )
        )

    manager._mount_storage_binding = track_mount  # type: ignore[method-assign]

    first = await manager.acquire_for_prepared_execution(
        _build_prepared_execution(),
        runtime_environment={},
    )
    reopened = await manager.acquire_existing_session_sandbox(
        session_sandbox_id=first.session_sandbox_id,
        session_id="sess_123",
        message_id="msg_456",
        attempt=2,
        runtime_environment={},
    )

    assert first.provisioned is True
    assert reopened.provisioned is False
    assert mount_calls == [
        ("org_123", "sess_123", "stb_123"),
        ("org_123", "sess_123", "stb_123"),
    ]


@pytest.mark.asyncio
async def test_e2b_session_sandbox_backend_uses_build_qualified_launch_ref(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    create_calls: list[dict[str, object]] = []

    class FakeProvider:
        def __init__(
            self,
            *,
            template: str | None = None,
            api_key: str | None = None,
            secure: bool = True,
        ) -> None:
            create_calls.append(
                {
                    "template": template,
                    "api_key": api_key,
                    "secure": secure,
                }
            )

        async def create_sandbox(
            self,
            *,
            session_id: str,
            message_id: str,
            attempt: int,
            envs: dict[str, str],
            metadata: dict[str, str],
            timeout_seconds: int,
        ) -> SimpleNamespace:
            create_calls[-1]["request"] = {
                "session_id": session_id,
                "message_id": message_id,
                "attempt": attempt,
                "envs": envs,
                "metadata": metadata,
                "timeout_seconds": timeout_seconds,
            }
            return SimpleNamespace(
                sandbox_id="sbx_123",
                backend_name="e2b",
                bundle_root="/bundle",
                workspace_root="/workspace",
            )

    monkeypatch.setattr(
        e2b_session_backend_module,
        "E2BRuntimeSandboxProvider",
        FakeProvider,
    )

    backend = E2BSessionSandboxBackend(fallback_template="fallback-template")
    sandbox = await backend.provision_sandbox(
        SessionSandboxProvisionRequest(
            session_id="sess_123",
            message_id="msg_123",
            attempt=1,
            runtime_environment={"OPENAI_API_KEY": "sk-test"},
            execution_backend=ResolvedExecutionBackend(
                id="execb_123",
                provider=ExecutionBackendProvider.E2B,
                config=ResolvedE2BExecutionBackendConfig(api_key="test-key"),
            ),
            prepared_runtime=PreparedRuntimeDescriptor(
                id="prrt_123",
                execution_backend_id="execb_123",
                provider=ExecutionBackendProvider.E2B,
                prepared_ref="dari-123-456",
                template_id=None,
                metadata_json={
                    "template_id": "tpl_123",
                    "build_id": "bld_123",
                },
            ),
            timeout_seconds=300,
            metadata={"version_id": "ver_123"},
        )
    )

    assert sandbox.sandbox_id == "sbx_123"
    assert create_calls == [
        {
            "template": "dari-123-456:bld_123",
            "api_key": "test-key",
            "secure": True,
            "request": {
                "session_id": "sess_123",
                "message_id": "msg_123",
                "attempt": 1,
                "envs": {"OPENAI_API_KEY": "sk-test"},
                "metadata": {"version_id": "ver_123"},
                "timeout_seconds": 300,
            },
        }
    ]


@pytest.mark.asyncio
async def test_suspend_and_terminate_update_session_sandbox_status(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    object_store = InMemoryObjectStore()
    await _seed_context(session_factory, object_store=object_store)
    manager = _build_manager(
        session_factory,
        object_store=object_store,
        backend_resolver=FakeExecutionBackendResolver(
            ResolvedExecutionBackend(
                id="execb_123",
                provider=ExecutionBackendProvider.E2B,
                config=ResolvedE2BExecutionBackendConfig(api_key="test-key"),
            )
        ),
    )
    acquired = await manager.acquire_for_prepared_execution(
        _build_prepared_execution(),
        runtime_environment={},
    )

    await manager.suspend_session_sandbox(acquired.session_sandbox_id)

    async with session_factory() as session:
        stopped = await session.get(SessionSandbox, acquired.session_sandbox_id)

    assert stopped is not None
    assert stopped.status is SessionSandboxStatus.STOPPED
    assert stopped.provider_handle_json == {
        "sandbox_id": acquired.sandbox.sandbox_id,
        "backend_name": "local",
    }

    await manager.terminate_session_sandbox(acquired.session_sandbox_id)

    async with session_factory() as session:
        closed = await session.get(SessionSandbox, acquired.session_sandbox_id)

    assert closed is not None
    assert closed.status is SessionSandboxStatus.CLOSED
    assert closed.provider_handle_json is None
    assert closed.closed_at is not None


def _build_bundle_archive_bytes(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(
        fileobj=buffer, mode="w:gz", format=tarfile.PAX_FORMAT
    ) as archive:
        for relative_path, payload in files.items():
            member = tarfile.TarInfo(relative_path)
            member.size = len(payload)
            member.mode = 0o644
            member.mtime = 0
            archive.addfile(member, io.BytesIO(payload))
    return buffer.getvalue()
