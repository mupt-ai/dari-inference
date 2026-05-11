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

from agent_host.contracts import PiToolExecutionContext
from agent_host.db import (
    Agent,
    Organization,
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
    ResolvedSandboxCredentials,
    SandboxCommandResult,
    SessionSandboxBackendRegistry,
    SessionSandboxManager,
)
import agent_host.execution.sandboxes.e2b.session_backend as e2b_session_backend_module
from agent_host.execution.sandboxes.e2b.session_backend import (
    E2BSessionSandboxBackend,
    _resolve_e2b_launch_ref,
)
from agent_host.execution.sandboxes import (
    PreparedRuntimeDescriptor,
    SessionSandboxProvisionRequest,
)
from agent_host.execution.sandboxes.sessions import (
    _build_gcsfuse_mount_script,
    _manifest_storage_mount_path,
    _storage_mount_target,
)


class ArchivePathRecordingSandbox:
    sandbox_id = "sandbox_123"
    backend_name = "test"
    bundle_root = "/bundle"
    workspace_root = "/workspace"

    def __init__(self) -> None:
        self.directories: list[str] = []
        self.commands: list[str] = []
        self.writes: dict[str, bytes | str] = {}

    async def run_command(self, *, command, envs, timeout_seconds, stdin_text=None):
        del envs, timeout_seconds, stdin_text
        command_text = str(command[-1])
        self.commands.append(command_text)
        if "/workspace/.dari/source-bundle.tar.gz" in command_text:
            return SandboxCommandResult(
                exit_code=1,
                stdout="",
                stderr=(
                    "rm: cannot remove '/workspace/.dari/source-bundle.tar.gz': "
                    "Permission denied"
                ),
            )
        return SandboxCommandResult(exit_code=0, stdout="", stderr="")

    async def path_exists(self, path: str) -> bool:
        return path in self.writes

    async def make_dir(self, path: str) -> bool:
        self.directories.append(path)
        return True

    async def read_file(self, path: str) -> bytes:
        value = self.writes[path]
        if isinstance(value, str):
            return value.encode("utf-8")
        return value

    async def write_file(self, path: str, data: bytes | str) -> None:
        self.writes[path] = data

    def get_host(self, port: int) -> str:
        return f"localhost:{port}"

    async def pause(self) -> None:
        return None

    async def close(self) -> None:
        return None


class FakeOrganizationCredentialResolver:
    def __init__(
        self,
        values: dict[str, str] | None = None,
        *,
        managed_names: set[str] | None = None,
    ) -> None:
        self._values = {} if values is None else dict(values)
        self._managed_names: set[str] = set(managed_names or set())
        self.calls: list[tuple[str, str, bool]] = []

    async def resolve_one(
        self,
        organization_id: str,
        name: str,
        *,
        touch_last_used: bool = True,
    ) -> SimpleNamespace:
        self.calls.append((organization_id, name, touch_last_used))
        return SimpleNamespace(
            value=self._values[name],
            managed=name in self._managed_names,
        )

    def managed_key_for(self, name: str) -> str | None:
        if name not in self._managed_names:
            return None
        return self._values.get(name)


def _build_bundle_archive_bytes(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, contents in files.items():
            info = tarfile.TarInfo(name=name)
            info.size = len(contents)
            archive.addfile(info, io.BytesIO(contents))
    return buffer.getvalue()


@pytest.mark.asyncio
async def test_materialize_source_bundle_uses_temp_archive_outside_workspace() -> None:
    object_store = InMemoryObjectStore()
    await object_store.write_object(
        bucket="source-bucket",
        object_key="source-snapshots/src_123/source.tar.gz",
        content_type="application/gzip",
        payload=_build_bundle_archive_bytes({"dari.yml": b"name: support-agent\n"}),
    )
    manager = SessionSandboxManager(
        session_factory=object(),
        object_store=object_store,
        source_snapshot_bucket="source-bucket",
        credential_resolver=object(),
        backend_registry=SessionSandboxBackendRegistry({}),
    )
    sandbox = ArchivePathRecordingSandbox()

    await manager._materialize_source_bundle(
        sandbox=sandbox,
        source_bundle_bucket="source-bucket",
        source_bundle_key="source-snapshots/src_123/source.tar.gz",
    )

    assert "/tmp/dari-agent-host-source-bundle/source-bundle.tar.gz" in sandbox.writes
    assert all(not path.startswith("/workspace/") for path in sandbox.writes)
    assert all(
        "/workspace/.dari/source-bundle.tar.gz" not in command
        for command in sandbox.commands
    )


def _build_stored_manifest_json(
    *,
    sandbox: dict[str, object],
) -> dict[str, object]:
    sandbox_with_dockerfile = dict(sandbox)
    sandbox_with_dockerfile.setdefault("dockerfile", "Dockerfile")
    return {
        "name": "support-agent",
        "harness": "pi",
        "instructions": {"system": "prompts/system.md"},
        "llm": {"model": "openai/gpt-5.5"},
        "sandbox": sandbox_with_dockerfile,
        "built_in_tools": [],
        "custom_tools": [],
    }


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
    manifest_sandbox: dict[str, str] | None = None,
) -> dict[str, str]:
    sandbox_config = manifest_sandbox or {
        "provider": "e2b",
        "provider_api_key_secret": "E2B_API_KEY",
    }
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
        "agent_host": {
            "execution_backend": "sandbox",
        }
    }
    if include_prepared_runtime:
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
            manifest_json=_build_stored_manifest_json(sandbox=sandbox_config),
            source_bundle_key=source_bundle_key,
            source_metadata=None,
            runtime_metadata_json=runtime_metadata_json,
            created_by_api_key_id=None,
        )
        session_record = Session(
            id="sess_123",
            organization_id=organization.id,
            agent_id=agent.id,
            version_id=version.id,
            storage_binding_id=None,
            status=SessionStatus.IDLE.value,
            last_message_id=None,
            last_message_status=None,
        )
        agent.active_version_id = version.id
        session.add_all(
            [user, organization, agent, source_snapshot, version, session_record]
        )
        await session.commit()

    return {
        "session_id": "sess_123",
        "message_id": "msg_123",
        "version_id": "ver_123",
    }


def test_resolve_e2b_launch_ref_uses_manifest_template_id() -> None:
    descriptor = PreparedRuntimeDescriptor(
        provider=ExecutionBackendProvider.E2B,
        template_id="tpl_manifest",
    )
    assert _resolve_e2b_launch_ref(prepared_runtime=descriptor) == "tpl_manifest"


def test_resolve_e2b_launch_ref_requires_prepared_runtime() -> None:
    with pytest.raises(RuntimeError, match="requires a prepared runtime template"):
        _resolve_e2b_launch_ref(prepared_runtime=None)


@pytest.mark.asyncio
async def test_e2b_session_sandbox_backend_provisions_with_manifest_template(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    create_calls: list[dict[str, object]] = []

    class FakeProvider:
        def __init__(self, *, template=None, api_key=None, secure=True) -> None:  # noqa: ANN001
            create_calls.append({"template": template, "api_key": api_key})

        async def create_sandbox(
            self,
            *,
            session_id: str,
            message_id: str,
            attempt: int,
            envs: dict[str, str],
            metadata: dict[str, str],
            timeout_seconds: int,
            internet_access: bool = False,
        ) -> SimpleNamespace:
            create_calls[-1]["request"] = {
                "session_id": session_id,
                "message_id": message_id,
                "attempt": attempt,
                "envs": envs,
                "metadata": metadata,
                "timeout_seconds": timeout_seconds,
                "internet_access": internet_access,
            }
            return SimpleNamespace(
                sandbox_id="sbx_123",
                backend_name="e2b",
                bundle_root="/workspace",
                workspace_root="/workspace",
            )

    monkeypatch.setattr(
        e2b_session_backend_module,
        "E2BRuntimeSandboxProvider",
        FakeProvider,
    )

    backend = E2BSessionSandboxBackend()
    sandbox = await backend.provision_sandbox(
        SessionSandboxProvisionRequest(
            session_id="sess_123",
            message_id="msg_123",
            attempt=1,
            runtime_environment={"OPENAI_API_KEY": "sk-test"},
            credentials=ResolvedSandboxCredentials(
                provider=ExecutionBackendProvider.E2B,
                api_key="test-key",
            ),
            prepared_runtime=PreparedRuntimeDescriptor(
                provider=ExecutionBackendProvider.E2B,
                template_id="tpl_manifest",
            ),
            timeout_seconds=300,
            metadata={"version_id": "ver_123"},
            internet_access=True,
        )
    )

    assert sandbox.sandbox_id == "sbx_123"
    assert create_calls == [
        {
            "template": "tpl_manifest",
            "api_key": "test-key",
            "request": {
                "session_id": "sess_123",
                "message_id": "msg_123",
                "attempt": 1,
                "envs": {"OPENAI_API_KEY": "sk-test"},
                "metadata": {"version_id": "ver_123"},
                "timeout_seconds": 300,
                "internet_access": True,
            },
        }
    ]


@pytest.mark.asyncio
async def test_e2b_session_sandbox_backend_rejects_non_e2b_credentials() -> None:
    backend = E2BSessionSandboxBackend()
    with pytest.raises(RuntimeError):
        await backend.provision_sandbox(
            SessionSandboxProvisionRequest(
                session_id="sess_123",
                message_id="msg_123",
                attempt=1,
                runtime_environment={},
                credentials=ResolvedSandboxCredentials(
                    provider=ExecutionBackendProvider.MODAL,
                    api_key="whatever",
                ),
                prepared_runtime=None,
                timeout_seconds=60,
                metadata={},
            )
        )


@pytest.mark.asyncio
async def test_session_sandbox_manager_requires_manifest_sandbox(
    session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
) -> None:
    object_store = InMemoryObjectStore()
    context = await _seed_context(
        session_factory, object_store=object_store, include_prepared_runtime=False
    )
    # Overwrite the manifest to drop the sandbox block.
    async with session_factory() as session:
        version = await session.get(Version, context["version_id"])
        assert version is not None
        version.manifest_json = {
            "name": "support-agent",
            "harness": "pi",
            "instructions": {"system": "prompts/system.md"},
            "llm": {"model": "openai/gpt-5.5"},
            "runtime": {"dockerfile": "Dockerfile"},
            "built_in_tools": [],
            "custom_tools": [],
        }
        await session.commit()

    credential_resolver = FakeOrganizationCredentialResolver({"E2B_API_KEY": "sk"})
    registry = SessionSandboxBackendRegistry(
        {ExecutionBackendProvider.E2B: LocalSessionSandboxBackend()}
    )
    manager = SessionSandboxManager(
        session_factory,
        object_store=object_store,
        source_snapshot_bucket="source-bucket",
        credential_resolver=credential_resolver,
        backend_registry=registry,
    )

    with pytest.raises((RuntimeError, ValueError)):
        await manager.acquire_for_tool_execution(
            PiToolExecutionContext(
                session_id=context["session_id"],
                message_id=context["message_id"],
                attempt=1,
                version_id=context["version_id"],
            ),
            runtime_environment={},
        )
    del tmp_path


@pytest.mark.asyncio
async def test_session_sandbox_manager_provisions_from_manifest_sandbox(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    object_store = InMemoryObjectStore()
    context = await _seed_context(session_factory, object_store=object_store)

    credential_resolver = FakeOrganizationCredentialResolver(
        {"E2B_API_KEY": "manifest-e2b-key"}
    )
    local_backend = LocalSessionSandboxBackend()
    registry = SessionSandboxBackendRegistry(
        {ExecutionBackendProvider.E2B: local_backend}
    )
    manager = SessionSandboxManager(
        session_factory,
        object_store=object_store,
        source_snapshot_bucket="source-bucket",
        credential_resolver=credential_resolver,
        backend_registry=registry,
    )

    acquisition = await manager.acquire_for_tool_execution(
        PiToolExecutionContext(
            session_id=context["session_id"],
            message_id=context["message_id"],
            attempt=1,
            version_id=context["version_id"],
        ),
        runtime_environment={"OPENAI_API_KEY": "sk-test"},
    )

    assert acquisition.provisioned is True
    assert acquisition.sandbox.sandbox_id is not None

    async with session_factory() as session:
        record = await session.get(SessionSandbox, acquisition.session_sandbox_id)
        assert record is not None
        assert record.session_id == context["session_id"]
        assert record.version_id == context["version_id"]
        assert record.provider is ExecutionBackendProvider.E2B
        assert record.status is SessionSandboxStatus.ACTIVE
        assert record.provider_handle_json == {
            "sandbox_id": acquisition.sandbox.sandbox_id,
            "backend_name": acquisition.sandbox.backend_name,
        }

    assert credential_resolver.calls == [
        ("org_123", "E2B_API_KEY", True),
    ]


@pytest.mark.asyncio
async def test_session_sandbox_manager_passes_session_internet_access_to_backend(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    object_store = InMemoryObjectStore()
    context = await _seed_context(session_factory, object_store=object_store)

    async with session_factory() as session:
        session_record = await session.get(Session, context["session_id"])
        assert session_record is not None
        session_record.internet_access = True
        await session.commit()

    class RecordingBackend(LocalSessionSandboxBackend):
        def __init__(self) -> None:
            super().__init__()
            self.requests: list[SessionSandboxProvisionRequest] = []

        async def provision_sandbox(
            self,
            request: SessionSandboxProvisionRequest,
        ):
            self.requests.append(request)
            return await super().provision_sandbox(request)

    backend = RecordingBackend()
    manager = SessionSandboxManager(
        session_factory,
        object_store=object_store,
        source_snapshot_bucket="source-bucket",
        credential_resolver=FakeOrganizationCredentialResolver(
            {"E2B_API_KEY": "manifest-e2b-key"}
        ),
        backend_registry=SessionSandboxBackendRegistry(
            {ExecutionBackendProvider.E2B: backend}
        ),
    )

    acquisition = await manager.acquire_for_tool_execution(
        PiToolExecutionContext(
            session_id=context["session_id"],
            message_id=context["message_id"],
            attempt=1,
            version_id=context["version_id"],
        ),
        runtime_environment={},
    )

    assert [request.internet_access for request in backend.requests] == [True]
    async with session_factory() as session:
        record = await session.get(SessionSandbox, acquisition.session_sandbox_id)
        assert record is not None
        assert record.metadata_json is not None
        assert record.metadata_json["internet_access"] is True

    await acquisition.sandbox.close()


@pytest.mark.asyncio
async def test_local_session_sandbox_materializes_bundle_even_with_prepared_runtime(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    object_store = InMemoryObjectStore()
    context = await _seed_context(
        session_factory,
        object_store=object_store,
        include_prepared_runtime=True,
    )

    credential_resolver = FakeOrganizationCredentialResolver(
        {"E2B_API_KEY": "manifest-e2b-key"}
    )
    manager = SessionSandboxManager(
        session_factory,
        object_store=object_store,
        source_snapshot_bucket="source-bucket",
        credential_resolver=credential_resolver,
        backend_registry=SessionSandboxBackendRegistry(
            {ExecutionBackendProvider.E2B: LocalSessionSandboxBackend()}
        ),
    )

    acquisition = await manager.acquire_for_tool_execution(
        PiToolExecutionContext(
            session_id=context["session_id"],
            message_id=context["message_id"],
            attempt=1,
            version_id=context["version_id"],
        ),
        runtime_environment={},
    )

    assert (
        await acquisition.sandbox.path_exists(
            f"{acquisition.sandbox.bundle_root}/bundle.txt"
        )
        is True
    )


class RecordingCostTracker:
    def __init__(self) -> None:
        self.llm_calls: list[dict[str, object]] = []
        self.sandbox_calls: list[dict[str, object]] = []

    async def record_llm_call(self, **kwargs: object) -> str | None:
        self.llm_calls.append(dict(kwargs))
        return None

    async def record_e2b_sandbox_runtime(self, **kwargs: object) -> str | None:
        self.sandbox_calls.append(dict(kwargs))
        return "cost_fake"


@pytest.mark.asyncio
async def test_session_sandbox_manager_records_cost_on_terminate(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    object_store = InMemoryObjectStore()
    context = await _seed_context(
        session_factory,
        object_store=object_store,
        manifest_sandbox={"provider": "e2b"},
    )

    credential_resolver = FakeOrganizationCredentialResolver(
        {"E2B_API_KEY": "managed-e2b-key"},
        managed_names={"E2B_API_KEY"},
    )
    cost_tracker = RecordingCostTracker()
    manager = SessionSandboxManager(
        session_factory,
        object_store=object_store,
        source_snapshot_bucket="source-bucket",
        credential_resolver=credential_resolver,
        backend_registry=SessionSandboxBackendRegistry(
            {ExecutionBackendProvider.E2B: LocalSessionSandboxBackend()}
        ),
        cost_tracker=cost_tracker,
    )
    acquisition = await manager.acquire_for_tool_execution(
        PiToolExecutionContext(
            session_id=context["session_id"],
            message_id=context["message_id"],
            attempt=1,
            version_id=context["version_id"],
        ),
        runtime_environment={},
    )
    await manager.terminate_session_sandbox(acquisition.session_sandbox_id)

    assert len(cost_tracker.sandbox_calls) == 1
    call = cost_tracker.sandbox_calls[0]
    attribution = call["attribution"]
    assert attribution.organization_id == "org_123"
    assert attribution.version_id == context["version_id"]
    assert attribution.session_id == context["session_id"]
    assert call["managed"] is True
    assert call["sandbox_id"] == acquisition.sandbox.sandbox_id


@pytest.mark.asyncio
async def test_session_sandbox_manager_records_one_event_per_suspend_resume_cycle(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Suspend → resume → suspend must record two non-overlapping intervals."""
    object_store = InMemoryObjectStore()
    context = await _seed_context(
        session_factory,
        object_store=object_store,
        manifest_sandbox={"provider": "e2b"},
    )

    credential_resolver = FakeOrganizationCredentialResolver(
        {"E2B_API_KEY": "managed-e2b-key"},
        managed_names={"E2B_API_KEY"},
    )
    cost_tracker = RecordingCostTracker()
    # One shared backend instance so the in-memory sandbox registry survives
    # a suspend/reconnect cycle (mirrors a real E2B session backend).
    manager = SessionSandboxManager(
        session_factory,
        object_store=object_store,
        source_snapshot_bucket="source-bucket",
        credential_resolver=credential_resolver,
        backend_registry=SessionSandboxBackendRegistry(
            {ExecutionBackendProvider.E2B: LocalSessionSandboxBackend()}
        ),
        cost_tracker=cost_tracker,
    )
    tool_context = PiToolExecutionContext(
        session_id=context["session_id"],
        message_id=context["message_id"],
        attempt=1,
        version_id=context["version_id"],
    )

    # Interval 1: provision → suspend.
    first_acquire = await manager.acquire_for_tool_execution(
        tool_context,
        runtime_environment={},
    )
    await manager.suspend_session_sandbox(first_acquire.session_sandbox_id)

    # Interval 2: reconnect → suspend.
    second_acquire = await manager.acquire_for_tool_execution(
        tool_context,
        runtime_environment={},
    )
    assert second_acquire.provisioned is False
    assert second_acquire.session_sandbox_id == first_acquire.session_sandbox_id
    await manager.suspend_session_sandbox(first_acquire.session_sandbox_id)

    # Terminate after suspend should not produce a third cost event.
    await manager.terminate_session_sandbox(first_acquire.session_sandbox_id)

    assert len(cost_tracker.sandbox_calls) == 2
    first, second = cost_tracker.sandbox_calls
    assert first["started_at"] <= first["ended_at"]
    assert second["started_at"] <= second["ended_at"]
    # The second interval must start no earlier than the first ended — i.e. we
    # don't bill the same seconds twice across suspend/resume.
    assert second["started_at"] >= first["ended_at"]


@pytest.mark.asyncio
async def test_session_sandbox_manager_does_not_record_cost_for_user_key(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    object_store = InMemoryObjectStore()
    context = await _seed_context(session_factory, object_store=object_store)

    credential_resolver = FakeOrganizationCredentialResolver(
        {"E2B_API_KEY": "user-supplied-e2b"},
        managed_names=set(),
    )
    cost_tracker = RecordingCostTracker()
    manager = SessionSandboxManager(
        session_factory,
        object_store=object_store,
        source_snapshot_bucket="source-bucket",
        credential_resolver=credential_resolver,
        backend_registry=SessionSandboxBackendRegistry(
            {ExecutionBackendProvider.E2B: LocalSessionSandboxBackend()}
        ),
        cost_tracker=cost_tracker,
    )
    acquisition = await manager.acquire_for_tool_execution(
        PiToolExecutionContext(
            session_id=context["session_id"],
            message_id=context["message_id"],
            attempt=1,
            version_id=context["version_id"],
        ),
        runtime_environment={},
    )
    await manager.terminate_session_sandbox(acquisition.session_sandbox_id)

    assert cost_tracker.sandbox_calls == []


@pytest.mark.asyncio
async def test_session_sandbox_manager_terminate_marks_closed(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    object_store = InMemoryObjectStore()
    context = await _seed_context(session_factory, object_store=object_store)

    credential_resolver = FakeOrganizationCredentialResolver(
        {"E2B_API_KEY": "manifest-e2b-key"}
    )
    registry = SessionSandboxBackendRegistry(
        {ExecutionBackendProvider.E2B: LocalSessionSandboxBackend()}
    )
    manager = SessionSandboxManager(
        session_factory,
        object_store=object_store,
        source_snapshot_bucket="source-bucket",
        credential_resolver=credential_resolver,
        backend_registry=registry,
    )

    acquisition = await manager.acquire_for_tool_execution(
        PiToolExecutionContext(
            session_id=context["session_id"],
            message_id=context["message_id"],
            attempt=1,
            version_id=context["version_id"],
        ),
        runtime_environment={},
    )
    await manager.terminate_session_sandbox(acquisition.session_sandbox_id)

    async with session_factory() as session:
        record = await session.get(SessionSandbox, acquisition.session_sandbox_id)
        assert record is not None
        assert record.status is SessionSandboxStatus.CLOSED
        assert record.provider_handle_json is None


def test_manifest_storage_mount_path_defaults_to_workspace_root() -> None:
    assert (
        _manifest_storage_mount_path(
            _build_stored_manifest_json(sandbox={"provider": "e2b"})
        )
        == "/workspace"
    )


def test_manifest_storage_mount_path_accepts_workspace_root() -> None:
    assert (
        _manifest_storage_mount_path(
            _build_stored_manifest_json(
                sandbox={"provider": "e2b", "storage_mount_path": "/workspace"}
            )
        )
        == "/workspace"
    )
    assert (
        _storage_mount_target(workspace_root="/workspace", mount_path="/workspace")
        == "/workspace"
    )


def test_build_gcsfuse_mount_script_quotes_arguments() -> None:
    script = _build_gcsfuse_mount_script(
        bucket="my bucket",
        only_dir="sessions/sess_123",
        key_directory="/tmp/dari-gcsfuse/sb_1",
        key_path="/tmp/dari-gcsfuse/sb_1/key.json",
        mount_target="/workspace",
    )
    assert "gcsfuse" in script
    assert "'my bucket'" in script
    assert "/tmp/dari-gcsfuse/sb_1/key.json" in script
    assert "/workspace" in script


def test_build_gcsfuse_mount_script_allows_workspace_root_target() -> None:
    script = _build_gcsfuse_mount_script(
        bucket="my-bucket",
        only_dir="sessions/sess_123",
        key_directory="/tmp/dari-gcsfuse/sb_1",
        key_path="/tmp/dari-gcsfuse/sb_1/key.json",
        mount_target="/workspace",
    )
    assert "gcsfuse" in script
    assert "MOUNT_TARGET=/workspace" in script


async def _write_storage_binding_credential(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    credential_name: str,
    sa_json: dict[str, object],
) -> str:
    from agent_host.db import OrganizationCredential

    credential_id = "cred_binding_123"
    async with session_factory() as session:
        session.add(
            OrganizationCredential(
                id=credential_id,
                organization_id="org_123",
                name=credential_name,
                ciphertext=json.dumps(sa_json),
                kms_key_name="test-kms",
                fingerprint="sha-binding",
                description=None,
                created_by_user_id="usr_123",
                updated_by_user_id="usr_123",
                last_used_at=None,
            )
        )
        await session.commit()
    return credential_id


@pytest.mark.asyncio
async def test_storage_binding_loader_raises_when_missing(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    from agent_host.execution.sandboxes.sessions import _load_storage_binding

    async with session_factory() as session:
        with pytest.raises(RuntimeError):
            await _load_storage_binding(session, "sb_missing")


@pytest.mark.asyncio
async def test_storage_binding_loader_returns_none_when_unset(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    from agent_host.execution.sandboxes.sessions import _load_storage_binding

    async with session_factory() as session:
        result = await _load_storage_binding(session, None)
        assert result is None


@pytest.mark.asyncio
async def test_storage_binding_loader_returns_record(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    from agent_host.execution.sandboxes.sessions import _load_storage_binding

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
        binding = StorageBinding(
            id="sb_1",
            organization_id="org_123",
            provider=StorageBindingProvider.GCS,
            name="workspace",
            bucket="my-bucket",
            base_prefix="root",
            service_account_key_credential_name="GCS_SA_KEY",
            created_by_user_id=user.id,
            updated_by_user_id=user.id,
        )
        session.add_all([user, organization, binding])
        await session.commit()

    async with session_factory() as session:
        result = await _load_storage_binding(session, "sb_1")
        assert result is not None
        assert result.bucket == "my-bucket"
