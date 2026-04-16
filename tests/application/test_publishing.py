from __future__ import annotations

from copy import deepcopy
import hashlib
import io
import json
import tarfile

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from agent_host.application import (
    AgentAccessError,
    AgentPublishingService,
    AgentNotFoundError,
    ExecutionBackendValidationError,
    InlineAgentPublishingService,
    PreparedRuntimeBuildError,
    PreparedRuntimeBuildPlatformError as ApplicationPreparedRuntimeBuildPlatformError,
    RuntimeImageBuildError,
    RuntimeImageBuildPlatformError as ApplicationRuntimeImageBuildPlatformError,
    SessionAccessError,
    SessionNotFoundError,
    SessionService,
    SourceSnapshotFinalizeError,
    SourceSnapshotInUseError,
    SourceSnapshotNotReadyError,
    SourceSnapshotService,
    build_create_source_snapshot_request,
)
from agent_host.contracts import (
    AgentManifest,
    CreateAgentRequest,
    CreateInlineAgentRequest,
    CreateSourceSnapshotRequest,
    InlineSourceBundle,
    PublishAgentVersionRequest,
    PublishInlineAgentVersionRequest,
)
from agent_host.db import (
    Agent,
    ExecutionBackend,
    OrganizationCredential,
    PreparedRuntimeRef,
    Session,
    SourceSnapshot,
    Version,
    metadata,
)
from agent_host.domain import (
    ArchiveFormat,
    ExecutionBackendProvider,
    ExecutionBackendStatus,
    SourceSnapshotAuditMetadata,
    SourceSnapshotOrigin,
    SourceSnapshotStatus,
)
from agent_host.execution import (
    InMemorySourceSnapshotObjectStore,
    InsecureTestCredentialCipher,
    InMemoryPreparedRuntimeBuilder,
    InMemoryRuntimeImageBuilder,
    OrganizationCredentialResolver,
    PreparedRuntimeBuildFailure,
    PreparedRuntimeBuildPlatformError,
    PreparedRuntimeBuilder,
    RuntimeImageBuildFailure,
    RuntimeImageBuildPlatformError,
    RuntimeImageBuilder,
)

DEFAULT_EXECUTION_BACKEND_ID = "execb_123"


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
    await seed_execution_backend(
        session,
        organization_id="principal_123",
        execution_backend_id=DEFAULT_EXECUTION_BACKEND_ID,
    )
    await seed_organization_credential(
        session,
        organization_id="principal_123",
        name="E2B_API_KEY",
        value="e2b_test_key",
    )
    await seed_organization_credential(
        session,
        organization_id="principal_123",
        name="E2B_TEST_API_KEY",
        value="e2b_test_key",
    )
    await seed_organization_credential(
        session,
        organization_id="principal_123",
        name="E2B_PUBLISH_KEY",
        value="e2b_publish_key",
    )
    await seed_organization_credential(
        session,
        organization_id="principal_123",
        name="E2B_MANIFEST_KEY",
        value="e2b_manifest_key",
    )
    store = InMemorySourceSnapshotObjectStore()
    return session, engine, store


def build_manifest(**overrides: object) -> AgentManifest:
    payload: dict[str, object] = {
        "name": "support-agent",
        "harness": "pi",
        "instructions": {"system": "prompts/system.md"},
        "runtime": {"dockerfile": "Dockerfile"},
        "built_in_tools": [
            {"name": "sandbox.exec", "execution_mode": "ephemeral"},
        ],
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
            }
        ],
        "skills": [
            {
                "name": "review",
                "source_path": "skills/review",
                "skill_file": "skills/review/SKILL.md",
                "description": "Review code changes.",
            }
        ],
    }
    payload.update(overrides)
    return AgentManifest.from_mapping(payload)


def build_bundle_archive_bytes(
    *,
    harness: str = "pi",
    sandbox: dict[str, str] | None = None,
    llm: dict[str, str] | None = None,
    system_prompt: str = "You are a managed application test bundle.\n",
    suffix: bytes = b"",
) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(
        fileobj=buffer, mode="w:gz", format=tarfile.PAX_FORMAT
    ) as archive:
        files = {
            "dari.yml": (
                "\n".join(
                    [
                        "name: support-agent",
                        f"harness: {harness}",
                        "instructions:",
                        "  system: prompts/system.md",
                        "runtime:",
                        "  dockerfile: Dockerfile",
                        *(
                            []
                            if sandbox is None
                            else [
                                "sandbox:",
                                f"  provider: {sandbox['provider']}",
                                "  provider_api_key_secret: "
                                f"{sandbox['provider_api_key_secret']}",
                            ]
                        ),
                        *(
                            []
                            if llm is None
                            else [
                                "llm:",
                                f"  model: {llm['model']}",
                                f"  base_url: {llm['base_url']}",
                                f"  api_key_secret: {llm['api_key_secret']}",
                            ]
                        ),
                        "tools:",
                        "  - name: repo_search",
                        "    path: tools/repo_search",
                        "    kind: main",
                        "  - name: sandbox.exec",
                        "    kind: ephemeral",
                        "skills:",
                        "  - name: review",
                        "    path: skills/review",
                    ]
                )
                + "\n"
            ).encode("utf-8"),
            "Dockerfile": b"FROM node:20-bookworm\nWORKDIR /bundle\nCOPY . /bundle\n",
            "prompts/system.md": system_prompt.encode("utf-8"),
            "skills/review/SKILL.md": (
                "\n".join(
                    [
                        "---",
                        "name: review",
                        "description: Review code changes.",
                        "---",
                        "",
                        "Review the current code changes.",
                    ]
                )
                + "\n"
            ).encode("utf-8"),
            "tools/repo_search/tool.yml": (
                "\n".join(
                    [
                        "name: repo_search",
                        "description: Search the repository for matching content.",
                        "input_schema: input.schema.json",
                        "runtime: typescript",
                        "handler: handler.ts:main",
                    ]
                )
                + "\n"
            ).encode("utf-8"),
            "tools/repo_search/handler.ts": (
                b"export async function main() { return { matches: [] }; }\n" + suffix
            ),
            "tools/repo_search/input.schema.json": (
                b'{"type":"object","properties":{"query":{"type":"string"}}}'
            ),
        }
        for relative_path, payload in files.items():
            member = tarfile.TarInfo(relative_path)
            member.size = len(payload)
            member.mode = 0o644
            member.mtime = 0
            archive.addfile(member, io.BytesIO(payload))
    return buffer.getvalue()


def test_build_manifest_round_trips_llm_configuration() -> None:
    manifest = build_manifest(
        llm={
            "model": "gpt-4.1-mini",
            "base_url": "https://openai-compatible.example/v1",
            "api_key_secret": "COMPAT_API_KEY",
        }
    )

    assert manifest.llm is not None
    assert manifest.llm.model == "gpt-4.1-mini"
    assert manifest.to_dict()["llm"] == {
        "model": "gpt-4.1-mini",
        "base_url": "https://openai-compatible.example/v1",
        "api_key_secret": "COMPAT_API_KEY",
    }


def test_build_manifest_rejects_llm_secret_conflicts() -> None:
    with pytest.raises(
        ValueError,
        match="Manifest llm.api_key_secret must not also appear in secrets.",
    ):
        build_manifest(
            llm={
                "model": "gpt-4.1-mini",
                "base_url": "https://openai-compatible.example/v1",
                "api_key_secret": "COMPAT_API_KEY",
            },
            secrets=["COMPAT_API_KEY"],
        )


def test_build_manifest_round_trips_sandbox_configuration() -> None:
    manifest = build_manifest(
        sandbox={
            "provider": "e2b",
            "provider_api_key_secret": "E2B_TEST_API_KEY",
        }
    )

    assert manifest.sandbox is not None
    assert manifest.sandbox.provider is ExecutionBackendProvider.E2B
    assert manifest.to_dict()["sandbox"] == {
        "provider": "e2b",
        "provider_api_key_secret": "E2B_TEST_API_KEY",
    }


def test_build_manifest_rejects_non_e2b_sandbox_provider() -> None:
    with pytest.raises(
        ValueError,
        match="Manifest sandbox.provider 'daytona' is not supported yet.",
    ):
        build_manifest(
            sandbox={
                "provider": "daytona",
                "provider_api_key_secret": "DAYTONA_TEST_API_KEY",
            }
        )


def build_expected_runtime_metadata(
    runtime_metadata: dict[str, object] | None = None,
    *,
    system_prompt: str = "You are a managed application test bundle.\n",
) -> dict[str, object]:
    expected = {} if runtime_metadata is None else deepcopy(runtime_metadata)
    agent_host = expected.setdefault("agent_host", {})
    assert isinstance(agent_host, dict)
    managed_resources = agent_host.setdefault("managed_resources", {})
    assert isinstance(managed_resources, dict)
    managed_resources["system_prompt"] = system_prompt
    return expected


def build_snapshot_request(
    archive_bytes: bytes,
    *,
    origin: SourceSnapshotOrigin = SourceSnapshotOrigin.LOCAL_CLI,
) -> CreateSourceSnapshotRequest:
    return CreateSourceSnapshotRequest(
        archive_sha256=hashlib.sha256(archive_bytes).hexdigest(),
        size_bytes=len(archive_bytes),
        archive_format=ArchiveFormat.TAR_GZ,
        origin=origin,
    )


async def create_ready_bundle_snapshot(
    *,
    session: AsyncSession,
    service: SourceSnapshotService,
    store: InMemorySourceSnapshotObjectStore,
    archive_bytes: bytes,
    principal_id: str = "principal_123",
    origin: SourceSnapshotOrigin = SourceSnapshotOrigin.LOCAL_CLI,
):
    reserved = await service.create_source_snapshot(
        session,
        build_snapshot_request(archive_bytes, origin=origin),
        principal_id=principal_id,
    )
    await store.upload_bytes(reserved.upload_url, archive_bytes)
    await service.finalize_source_snapshot(
        session,
        reserved.source_snapshot_id,
        principal_id=principal_id,
    )
    return reserved


class FakeExecutionBackendControlPlane:
    def validate_publish_selection(self, *, provider) -> None:  # noqa: ANN001
        del provider


class FailingRuntimeImageBuilder:
    def __init__(self, exc: Exception) -> None:
        self._exc = exc

    async def build_runtime_image(self, request) -> None:  # noqa: ANN001
        del request
        raise self._exc

    async def delete_runtime_image(self, request) -> None:  # noqa: ANN001
        del request


class FailingPreparedRuntimeBuilder:
    def __init__(self, exc: Exception) -> None:
        self._exc = exc

    async def build_prepared_runtime(self, request) -> None:  # noqa: ANN001
        del request
        raise self._exc

    async def delete_prepared_runtime(self, request) -> None:  # noqa: ANN001
        del request


def build_publishing_service(
    *,
    store: InMemorySourceSnapshotObjectStore,
    session: AsyncSession,
    execution_backend_control_plane: FakeExecutionBackendControlPlane | None = None,
    runtime_image_builder: RuntimeImageBuilder | None = None,
    prepared_runtime_builder: PreparedRuntimeBuilder | None = None,
) -> AgentPublishingService:
    session_factory = async_sessionmaker(
        session.bind,
        expire_on_commit=False,
    )
    credential_resolver = OrganizationCredentialResolver(
        session_factory,
        cipher=InsecureTestCredentialCipher(),
    )
    return AgentPublishingService(
        object_store=store,
        execution_backend_control_plane=execution_backend_control_plane,
        organization_credential_resolver=credential_resolver,
        runtime_image_builder=runtime_image_builder or InMemoryRuntimeImageBuilder(),
        prepared_runtime_builder=prepared_runtime_builder
        or InMemoryPreparedRuntimeBuilder(),
    )


async def seed_execution_backend(
    session: AsyncSession,
    *,
    organization_id: str,
    execution_backend_id: str = DEFAULT_EXECUTION_BACKEND_ID,
) -> ExecutionBackend:
    existing = await session.get(ExecutionBackend, execution_backend_id)
    if existing is not None:
        return existing

    cipher = InsecureTestCredentialCipher()
    credential_name = "E2B_TEST_API_KEY"
    credential_value = "e2b_test_key"
    credential_plaintext = credential_value
    config_plaintext = json.dumps(
        {"api_key_credential_name": credential_name},
        separators=(",", ":"),
    )

    session.add(
        OrganizationCredential(
            id="cred_123",
            organization_id=organization_id,
            name=credential_name,
            ciphertext=await cipher.encrypt(credential_plaintext),
            kms_key_name=cipher.key_name,
            value_fingerprint=hashlib.sha256(
                credential_plaintext.encode("utf-8")
            ).hexdigest(),
            created_by_user_id="usr_owner",
            updated_by_user_id="usr_owner",
        )
    )
    record = ExecutionBackend(
        id=execution_backend_id,
        organization_id=organization_id,
        name="Primary E2B",
        provider=ExecutionBackendProvider.E2B,
        status=ExecutionBackendStatus.READY,
        status_reason=None,
        ciphertext=await cipher.encrypt(config_plaintext),
        kms_key_name=cipher.key_name,
        config_fingerprint=hashlib.sha256(config_plaintext.encode("utf-8")).hexdigest(),
        created_by_user_id="usr_owner",
        updated_by_user_id="usr_owner",
    )
    session.add(record)
    await session.commit()
    return record


async def seed_organization_credential(
    session: AsyncSession,
    *,
    organization_id: str,
    name: str,
    value: str,
) -> OrganizationCredential:
    existing = await session.execute(
        select(OrganizationCredential).where(
            OrganizationCredential.organization_id == organization_id,
            OrganizationCredential.name == name,
        )
    )
    record = existing.scalar_one_or_none()
    if record is not None:
        return record

    cipher = InsecureTestCredentialCipher()
    record = OrganizationCredential(
        id=f"cred_{name.lower()}",
        organization_id=organization_id,
        name=name,
        ciphertext=await cipher.encrypt(value),
        kms_key_name=cipher.key_name,
        value_fingerprint=hashlib.sha256(value.encode("utf-8")).hexdigest(),
        created_by_user_id="usr_owner",
        updated_by_user_id="usr_owner",
    )
    session.add(record)
    await session.commit()
    return record


def test_manifest_rejects_unsupported_prompt_field() -> None:
    with pytest.raises(
        ValueError,
        match="Manifest manifest contains unsupported fields: 'prompt'",
    ):
        AgentManifest.from_mapping(
            {
                "name": "support-agent",
                "harness": "pi",
                "prompt": "prompts/system.md",
                "instructions": {"system": "prompts/system.md"},
                "runtime": {"dockerfile": "Dockerfile"},
                "built_in_tools": [
                    {"name": "sandbox.exec", "execution_mode": "ephemeral"}
                ],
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
                    }
                ],
            }
        )


@pytest.mark.asyncio
async def test_create_and_finalize_source_snapshot() -> None:
    session, engine, store = await build_session()
    service = SourceSnapshotService(bucket="dev-bucket", object_store=store)
    request = CreateSourceSnapshotRequest(
        archive_sha256="15e2b0d3c33891ebb0f1ef609ec419420c20e320ce94c65fbc8c3312448eb225",
        size_bytes=9,
        archive_format=ArchiveFormat.TAR_GZ,
        origin=SourceSnapshotOrigin.LOCAL_CLI,
    )

    reserved = await service.create_source_snapshot(
        session, request, principal_id="principal_123"
    )
    await store.upload_bytes(reserved.upload_url, b"123456789")

    finalized = await service.finalize_source_snapshot(
        session, reserved.source_snapshot_id, principal_id="principal_123"
    )
    snapshot = await session.get(SourceSnapshot, reserved.source_snapshot_id)

    assert reserved.bucket == "dev-bucket"
    assert reserved.object_key.startswith(
        f"source-snapshots/{reserved.source_snapshot_id}/sha256-"
    )
    assert finalized.status is SourceSnapshotStatus.READY
    assert snapshot is not None
    assert snapshot.status is SourceSnapshotStatus.READY

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_finalize_marks_snapshot_failed_on_checksum_mismatch() -> None:
    session, engine, store = await build_session()
    service = SourceSnapshotService(bucket="dev-bucket", object_store=store)
    reserved = await service.create_source_snapshot(
        session,
        CreateSourceSnapshotRequest(
            archive_sha256="3a6eb0790f39ac87c94f3856b2dd2c5d110e6811602261a9a923d3bb23adc8b7",
            size_bytes=4,
        ),
        principal_id="principal_123",
    )
    await store.upload_bytes(reserved.upload_url, b"oops")

    finalized = await service.finalize_source_snapshot(
        session, reserved.source_snapshot_id, principal_id="principal_123"
    )

    assert finalized.status is SourceSnapshotStatus.FAILED
    assert finalized.failure_reason == "Uploaded archive checksum did not match."

    await session.close()
    await engine.dispose()


@pytest.mark.parametrize(
    ("metadata", "expected_ci_run_id"),
    [
        ({"github_run_id": "42"}, "42"),
        ({"ci_run_id": "84"}, "84"),
    ],
)
def test_build_create_source_snapshot_request_normalizes_ci_run_id_aliases(
    metadata: dict[str, object],
    expected_ci_run_id: str,
) -> None:
    request = build_create_source_snapshot_request(
        archive_sha256="A" * 64,
        size_bytes=9,
        metadata=metadata,
    )

    assert request.archive_sha256 == "a" * 64
    assert request.origin is SourceSnapshotOrigin.CI
    assert request.audit_metadata.ci_run_id == expected_ci_run_id
    assert request.audit_metadata.ci_provider == "github_actions"


def test_build_create_source_snapshot_request_preserves_explicit_origin() -> None:
    request = build_create_source_snapshot_request(
        archive_sha256="B" * 64,
        size_bytes=9,
        metadata={
            "origin": "local_cli",
            "ci_run_id": "84",
            "ci_provider": "buildkite",
        },
    )

    assert request.origin is SourceSnapshotOrigin.LOCAL_CLI
    assert request.audit_metadata.ci_run_id == "84"
    assert request.audit_metadata.ci_provider == "buildkite"


def test_build_create_source_snapshot_request_infers_ci_origin_and_bool_fields() -> (
    None
):
    request = build_create_source_snapshot_request(
        archive_sha256="C" * 64,
        size_bytes=9,
        metadata={
            "commit_sha": "deadbeef",
            "ci_run_url": "https://example.test/runs/123",
            "git_dirty": True,
        },
    )

    assert request.origin is SourceSnapshotOrigin.CI
    assert request.audit_metadata.git_commit_sha == "deadbeef"
    assert request.audit_metadata.git_dirty is True
    assert request.audit_metadata.ci_run_url == "https://example.test/runs/123"


def test_build_create_source_snapshot_request_ignores_non_bool_git_dirty() -> None:
    request = build_create_source_snapshot_request(
        archive_sha256="D" * 64,
        size_bytes=9,
        metadata={"git_dirty": "true"},
    )

    assert request.origin is SourceSnapshotOrigin.LOCAL_CLI
    assert request.audit_metadata.git_dirty is None


@pytest.mark.asyncio
async def test_delete_source_snapshot_removes_unreferenced_ready_snapshot() -> None:
    session, engine, store = await build_session()
    service = SourceSnapshotService(bucket="dev-bucket", object_store=store)
    reserved = await service.create_source_snapshot(
        session,
        CreateSourceSnapshotRequest(
            archive_sha256="8d969eef6ecad3c29a3a629280e686cf0c3f5d5a86aff3ca12020c923adc6c92",
            size_bytes=6,
        ),
        principal_id="principal_123",
    )
    await store.upload_bytes(reserved.upload_url, b"123456")
    await service.finalize_source_snapshot(
        session, reserved.source_snapshot_id, principal_id="principal_123"
    )

    await service.delete_source_snapshot(
        session,
        reserved.source_snapshot_id,
        principal_id="principal_123",
    )
    snapshot = await session.get(SourceSnapshot, reserved.source_snapshot_id)
    object_metadata = await store.get_object_metadata(
        bucket="dev-bucket",
        object_key=reserved.object_key,
    )

    assert snapshot is None
    assert object_metadata is None

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_delete_source_snapshot_rejects_referenced_snapshot() -> None:
    session, engine, store = await build_session()
    source_snapshot_service = SourceSnapshotService(
        bucket="dev-bucket", object_store=store
    )
    publishing_service = build_publishing_service(store=store, session=session)
    archive_bytes = build_bundle_archive_bytes()
    ready_snapshot = await create_ready_bundle_snapshot(
        session=session,
        service=source_snapshot_service,
        store=store,
        archive_bytes=archive_bytes,
    )
    await publishing_service.create_agent(
        session,
        CreateAgentRequest(
            name="support-agent",
            source_snapshot_id=ready_snapshot.source_snapshot_id,
            manifest=build_manifest(),
            execution_backend_id=DEFAULT_EXECUTION_BACKEND_ID,
        ),
        principal_id="principal_123",
    )

    with pytest.raises(SourceSnapshotInUseError):
        await source_snapshot_service.delete_source_snapshot(
            session,
            ready_snapshot.source_snapshot_id,
            principal_id="principal_123",
        )

    snapshot = await session.get(SourceSnapshot, ready_snapshot.source_snapshot_id)
    object_metadata = await store.get_object_metadata(
        bucket="dev-bucket",
        object_key=ready_snapshot.object_key,
    )

    assert snapshot is not None
    assert object_metadata is not None

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_create_agent_and_publish_new_version_from_ready_snapshots() -> None:
    session, engine, store = await build_session()
    source_snapshot_service = SourceSnapshotService(
        bucket="dev-bucket", object_store=store
    )
    publishing_service = build_publishing_service(store=store, session=session)

    initial_archive = build_bundle_archive_bytes()
    initial = await create_ready_bundle_snapshot(
        session=session,
        service=source_snapshot_service,
        store=store,
        archive_bytes=initial_archive,
    )

    created = await publishing_service.create_agent(
        session,
        CreateAgentRequest(
            name="support-agent",
            source_snapshot_id=initial.source_snapshot_id,
            manifest=build_manifest(),
            runtime_metadata={"language": "python"},
            execution_backend_id=DEFAULT_EXECUTION_BACKEND_ID,
        ),
        principal_id="principal_123",
    )

    next_archive = build_bundle_archive_bytes(suffix=b"// v2\n")
    next_snapshot = await create_ready_bundle_snapshot(
        session=session,
        service=source_snapshot_service,
        store=store,
        archive_bytes=next_archive,
        origin=SourceSnapshotOrigin.CI,
    )

    published = await publishing_service.publish_agent_version(
        session,
        PublishAgentVersionRequest(
            agent_id=created.agent_id,
            source_snapshot_id=next_snapshot.source_snapshot_id,
            manifest=build_manifest(),
            execution_backend_id=DEFAULT_EXECUTION_BACKEND_ID,
        ),
        principal_id="principal_123",
    )
    agent = await session.get(Agent, created.agent_id)
    version = await session.get(Version, published.version_id)

    assert created.active_version_id == created.version_id
    assert published.agent_id == created.agent_id
    assert agent is not None
    assert agent.active_version_id == published.version_id
    assert version is not None
    assert version.source_snapshot_id == next_snapshot.source_snapshot_id
    assert version.source_bundle_key == next_snapshot.object_key
    assert version.manifest_json == build_manifest().to_dict()
    assert version.runtime_metadata_json == build_expected_runtime_metadata(
        {"language": "python"}
    )
    assert version.runtime_image_ref is not None
    assert version.runtime_image_ref.endswith(
        f"@sha256:{hashlib.sha256(next_archive).hexdigest()}"
    )
    assert version.runtime_image_digest == (
        f"sha256:{hashlib.sha256(next_archive).hexdigest()}"
    )

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_create_agent_persists_manifest_system_prompt_in_runtime_metadata() -> (
    None
):
    session, engine, store = await build_session()
    source_snapshot_service = SourceSnapshotService(
        bucket="dev-bucket", object_store=store
    )
    publishing_service = build_publishing_service(store=store, session=session)
    archive_bytes = build_bundle_archive_bytes(
        system_prompt="You are the bundle-defined system prompt.\n"
    )
    ready_snapshot = await create_ready_bundle_snapshot(
        session=session,
        service=source_snapshot_service,
        store=store,
        archive_bytes=archive_bytes,
    )

    created = await publishing_service.create_agent(
        session,
        CreateAgentRequest(
            name="support-agent",
            source_snapshot_id=ready_snapshot.source_snapshot_id,
            manifest=build_manifest(),
            execution_backend_id=DEFAULT_EXECUTION_BACKEND_ID,
        ),
        principal_id="principal_123",
    )
    version = await session.get(Version, created.version_id)

    assert version is not None
    assert version.runtime_metadata_json == build_expected_runtime_metadata(
        system_prompt="You are the bundle-defined system prompt.\n"
    )

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_publish_version_overwrites_system_prompt_and_preserves_managed_resources() -> (
    None
):
    session, engine, store = await build_session()
    source_snapshot_service = SourceSnapshotService(
        bucket="dev-bucket", object_store=store
    )
    publishing_service = build_publishing_service(store=store, session=session)

    initial_archive = build_bundle_archive_bytes(
        system_prompt="You are the first system prompt.\n"
    )
    initial = await create_ready_bundle_snapshot(
        session=session,
        service=source_snapshot_service,
        store=store,
        archive_bytes=initial_archive,
    )
    created = await publishing_service.create_agent(
        session,
        CreateAgentRequest(
            name="support-agent",
            source_snapshot_id=initial.source_snapshot_id,
            manifest=build_manifest(),
            runtime_metadata={
                "agent_host": {
                    "execution_backend": "sandbox",
                    "managed_resources": {
                        "files": [{"path": "AGENTS.md", "content": "# Keep me\n"}],
                        "tool_profile": {"builtin_tools": ["read", "bash"]},
                        "system_prompt": "stale",
                    },
                }
            },
            execution_backend_id=DEFAULT_EXECUTION_BACKEND_ID,
        ),
        principal_id="principal_123",
    )

    next_archive = build_bundle_archive_bytes(
        system_prompt="You are the updated system prompt.\n",
        suffix=b"// v2\n",
    )
    next_snapshot = await create_ready_bundle_snapshot(
        session=session,
        service=source_snapshot_service,
        store=store,
        archive_bytes=next_archive,
    )
    published = await publishing_service.publish_agent_version(
        session,
        PublishAgentVersionRequest(
            agent_id=created.agent_id,
            source_snapshot_id=next_snapshot.source_snapshot_id,
            manifest=build_manifest(),
            execution_backend_id=DEFAULT_EXECUTION_BACKEND_ID,
        ),
        principal_id="principal_123",
    )
    version = await session.get(Version, published.version_id)

    assert version is not None
    assert version.runtime_metadata_json == {
        "agent_host": {
            "execution_backend": "sandbox",
            "managed_resources": {
                "files": [{"path": "AGENTS.md", "content": "# Keep me\n"}],
                "tool_profile": {"builtin_tools": ["read", "bash"]},
                "system_prompt": "You are the updated system prompt.\n",
            },
        }
    }

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_create_agent_surfaces_runtime_image_build_failure() -> None:
    session, engine, store = await build_session()
    source_snapshot_service = SourceSnapshotService(
        bucket="dev-bucket", object_store=store
    )
    archive_bytes = build_bundle_archive_bytes()
    ready_snapshot = await create_ready_bundle_snapshot(
        session=session,
        service=source_snapshot_service,
        store=store,
        archive_bytes=archive_bytes,
    )
    publishing_service = build_publishing_service(
        store=store,
        session=session,
        runtime_image_builder=FailingRuntimeImageBuilder(
            RuntimeImageBuildFailure("Docker build failed.")
        ),
    )

    with pytest.raises(RuntimeImageBuildError, match="Docker build failed."):
        await publishing_service.create_agent(
            session,
            CreateAgentRequest(
                name="support-agent",
                source_snapshot_id=ready_snapshot.source_snapshot_id,
                manifest=build_manifest(),
                execution_backend_id=DEFAULT_EXECUTION_BACKEND_ID,
            ),
            principal_id="principal_123",
        )

    versions = list((await session.execute(select(Version))).scalars())
    agents = list((await session.execute(select(Agent))).scalars())
    assert versions == []
    assert agents == []

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_create_agent_surfaces_runtime_image_build_platform_failure() -> None:
    session, engine, store = await build_session()
    source_snapshot_service = SourceSnapshotService(
        bucket="dev-bucket", object_store=store
    )
    archive_bytes = build_bundle_archive_bytes()
    ready_snapshot = await create_ready_bundle_snapshot(
        session=session,
        service=source_snapshot_service,
        store=store,
        archive_bytes=archive_bytes,
    )
    publishing_service = build_publishing_service(
        store=store,
        session=session,
        runtime_image_builder=FailingRuntimeImageBuilder(
            RuntimeImageBuildPlatformError("Cloud Build is unavailable.")
        ),
    )

    with pytest.raises(
        ApplicationRuntimeImageBuildPlatformError,
        match="Cloud Build is unavailable.",
    ):
        await publishing_service.create_agent(
            session,
            CreateAgentRequest(
                name="support-agent",
                source_snapshot_id=ready_snapshot.source_snapshot_id,
                manifest=build_manifest(),
                execution_backend_id=DEFAULT_EXECUTION_BACKEND_ID,
            ),
            principal_id="principal_123",
        )

    versions = list((await session.execute(select(Version))).scalars())
    agents = list((await session.execute(select(Agent))).scalars())
    assert versions == []
    assert agents == []

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_create_pi_agent_surfaces_prepared_runtime_build_failure() -> None:
    session, engine, store = await build_session()
    source_snapshot_service = SourceSnapshotService(
        bucket="dev-bucket",
        object_store=store,
    )
    await seed_execution_backend(session, organization_id="principal_123")

    class TrackingRuntimeImageBuilder(InMemoryRuntimeImageBuilder):
        def __init__(self) -> None:
            super().__init__()
            self.last_result = None

        async def build_runtime_image(self, request):  # noqa: ANN001
            result = await super().build_runtime_image(request)
            self.last_result = result
            return result

    runtime_image_builder = TrackingRuntimeImageBuilder()
    archive_bytes = build_bundle_archive_bytes(harness="pi")
    ready_snapshot = await create_ready_bundle_snapshot(
        session=session,
        service=source_snapshot_service,
        store=store,
        archive_bytes=archive_bytes,
    )
    publishing_service = build_publishing_service(
        store=store,
        session=session,
        execution_backend_control_plane=FakeExecutionBackendControlPlane(),
        runtime_image_builder=runtime_image_builder,
        prepared_runtime_builder=FailingPreparedRuntimeBuilder(
            PreparedRuntimeBuildFailure("E2B template build failed.")
        ),
    )

    with pytest.raises(
        PreparedRuntimeBuildError,
        match="E2B template build failed.",
    ):
        await publishing_service.create_agent(
            session,
            CreateAgentRequest(
                name="support-agent",
                source_snapshot_id=ready_snapshot.source_snapshot_id,
                manifest=build_manifest(harness="pi"),
                execution_backend_id="execb_123",
            ),
            principal_id="principal_123",
        )

    assert list((await session.execute(select(PreparedRuntimeRef))).scalars()) == []
    assert list((await session.execute(select(Version))).scalars()) == []
    assert list((await session.execute(select(Agent))).scalars()) == []
    assert runtime_image_builder.last_result is not None
    assert runtime_image_builder.was_deleted(
        runtime_image_ref=runtime_image_builder.last_result.runtime_image_ref
    )

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_create_pi_agent_surfaces_prepared_runtime_build_platform_failure() -> (
    None
):
    session, engine, store = await build_session()
    source_snapshot_service = SourceSnapshotService(
        bucket="dev-bucket",
        object_store=store,
    )
    await seed_execution_backend(session, organization_id="principal_123")
    archive_bytes = build_bundle_archive_bytes(harness="pi")
    ready_snapshot = await create_ready_bundle_snapshot(
        session=session,
        service=source_snapshot_service,
        store=store,
        archive_bytes=archive_bytes,
    )
    publishing_service = build_publishing_service(
        store=store,
        session=session,
        execution_backend_control_plane=FakeExecutionBackendControlPlane(),
        prepared_runtime_builder=FailingPreparedRuntimeBuilder(
            PreparedRuntimeBuildPlatformError("E2B is unavailable.")
        ),
    )

    with pytest.raises(
        ApplicationPreparedRuntimeBuildPlatformError,
        match="E2B is unavailable.",
    ):
        await publishing_service.create_agent(
            session,
            CreateAgentRequest(
                name="support-agent",
                source_snapshot_id=ready_snapshot.source_snapshot_id,
                manifest=build_manifest(harness="pi"),
                execution_backend_id="execb_123",
            ),
            principal_id="principal_123",
        )

    assert list((await session.execute(select(PreparedRuntimeRef))).scalars()) == []
    assert list((await session.execute(select(Version))).scalars()) == []
    assert list((await session.execute(select(Agent))).scalars()) == []

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_publish_rejects_pending_snapshot() -> None:
    session, engine, store = await build_session()
    source_snapshot_service = SourceSnapshotService(
        bucket="dev-bucket", object_store=store
    )
    publishing_service = build_publishing_service(store=store, session=session)

    archive_bytes = build_bundle_archive_bytes()
    ready_snapshot = await create_ready_bundle_snapshot(
        session=session,
        service=source_snapshot_service,
        store=store,
        archive_bytes=archive_bytes,
    )
    created = await publishing_service.create_agent(
        session,
        CreateAgentRequest(
            name="support-agent",
            source_snapshot_id=ready_snapshot.source_snapshot_id,
            manifest=build_manifest(),
            execution_backend_id=DEFAULT_EXECUTION_BACKEND_ID,
        ),
        principal_id="principal_123",
    )
    pending_snapshot = await source_snapshot_service.create_source_snapshot(
        session,
        CreateSourceSnapshotRequest(
            archive_sha256="039058c6f2c0cb492c533b0a4d14ef77cc0f78abccced5287d84a1a2011cfb81",
            size_bytes=7,
        ),
        principal_id="principal_123",
    )

    with pytest.raises(SourceSnapshotNotReadyError):
        await publishing_service.publish_agent_version(
            session,
            PublishAgentVersionRequest(
                agent_id=created.agent_id,
                source_snapshot_id=pending_snapshot.source_snapshot_id,
                manifest=build_manifest(),
            ),
            principal_id="principal_123",
        )

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_create_pi_agent_requires_execution_backend_id_without_manifest_sandbox() -> (
    None
):
    session, engine, store = await build_session()
    source_snapshot_service = SourceSnapshotService(
        bucket="dev-bucket",
        object_store=store,
    )
    publishing_service = build_publishing_service(
        store=store,
        session=session,
        execution_backend_control_plane=FakeExecutionBackendControlPlane(),
    )
    initial_archive = build_bundle_archive_bytes(harness="pi")
    initial = await create_ready_bundle_snapshot(
        session=session,
        service=source_snapshot_service,
        store=store,
        archive_bytes=initial_archive,
    )

    with pytest.raises(
        ExecutionBackendValidationError,
        match="execution_backend_id is required for sdk 'pi'",
    ):
        await publishing_service.create_agent(
            session,
            CreateAgentRequest(
                name="support-agent",
                source_snapshot_id=initial.source_snapshot_id,
                manifest=build_manifest(harness="pi"),
            ),
            principal_id="principal_123",
        )

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_create_pi_agent_allows_manifest_sandbox_without_execution_backend_id() -> (
    None
):
    session, engine, store = await build_session()
    source_snapshot_service = SourceSnapshotService(
        bucket="dev-bucket",
        object_store=store,
    )
    prepared_runtime_builder = InMemoryPreparedRuntimeBuilder()
    publishing_service = build_publishing_service(
        store=store,
        session=session,
        execution_backend_control_plane=FakeExecutionBackendControlPlane(),
        prepared_runtime_builder=prepared_runtime_builder,
    )
    initial_archive = build_bundle_archive_bytes(
        harness="pi",
        sandbox={
            "provider": "e2b",
            "provider_api_key_secret": "E2B_TEST_API_KEY",
        },
    )
    initial = await create_ready_bundle_snapshot(
        session=session,
        service=source_snapshot_service,
        store=store,
        archive_bytes=initial_archive,
    )

    created = await publishing_service.create_agent(
        session,
        CreateAgentRequest(
            name="support-agent",
            source_snapshot_id=initial.source_snapshot_id,
            manifest=build_manifest(
                harness="pi",
                sandbox={
                    "provider": "e2b",
                    "provider_api_key_secret": "E2B_TEST_API_KEY",
                },
            ),
        ),
        principal_id="principal_123",
    )
    version = await session.get(Version, created.version_id)
    prepared_runtime_refs = list(
        (await session.execute(select(PreparedRuntimeRef))).scalars()
    )
    manifest_prepared_runtime = prepared_runtime_builder.get_result(
        version_id=created.version_id,
        execution_backend_id=None,
        provider=ExecutionBackendProvider.E2B,
    )

    assert version is not None
    assert manifest_prepared_runtime is not None
    assert version.execution_backend_id is None
    assert version.runtime_image_ref is None
    assert version.runtime_image_digest is None
    assert version.manifest_json["sandbox"] == {
        "provider": "e2b",
        "provider_api_key_secret": "E2B_TEST_API_KEY",
    }
    assert version.runtime_metadata_json == {
        "agent_host": {
            "managed_resources": {
                "system_prompt": "You are a managed application test bundle.\n"
            },
            "manifest_sandbox_prepared_runtime": {
                "provider": "e2b",
                "template_id": manifest_prepared_runtime.metadata_json["template_id"],
            },
        }
    }
    assert prepared_runtime_refs == []

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_create_pi_agent_pins_selected_execution_backend() -> None:
    session, engine, store = await build_session()
    source_snapshot_service = SourceSnapshotService(
        bucket="dev-bucket",
        object_store=store,
    )
    prepared_runtime_builder = InMemoryPreparedRuntimeBuilder()
    publishing_service = build_publishing_service(
        store=store,
        session=session,
        execution_backend_control_plane=FakeExecutionBackendControlPlane(),
        prepared_runtime_builder=prepared_runtime_builder,
    )
    initial_archive = build_bundle_archive_bytes(harness="pi")
    initial = await create_ready_bundle_snapshot(
        session=session,
        service=source_snapshot_service,
        store=store,
        archive_bytes=initial_archive,
    )

    created = await publishing_service.create_agent(
        session,
        CreateAgentRequest(
            name="support-agent",
            source_snapshot_id=initial.source_snapshot_id,
            manifest=build_manifest(harness="pi"),
            execution_backend_id=DEFAULT_EXECUTION_BACKEND_ID,
        ),
        principal_id="principal_123",
    )
    version = await session.get(Version, created.version_id)
    prepared_runtime_refs = list(
        (await session.execute(select(PreparedRuntimeRef))).scalars()
    )

    assert version is not None
    assert version.execution_backend_id == DEFAULT_EXECUTION_BACKEND_ID
    assert len(prepared_runtime_refs) == 1
    assert prepared_runtime_refs[0].version_id == created.version_id
    assert prepared_runtime_refs[0].execution_backend_id == DEFAULT_EXECUTION_BACKEND_ID
    assert prepared_runtime_refs[0].runtime_image_ref == version.runtime_image_ref
    assert (
        prepared_runtime_refs[0].prepared_ref
        == prepared_runtime_builder.get_result(
            version_id=created.version_id,
            execution_backend_id=DEFAULT_EXECUTION_BACKEND_ID,
        ).prepared_ref
    )

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_publish_pi_version_requires_explicit_execution_backend_id_without_manifest_sandbox() -> (
    None
):
    session, engine, store = await build_session()
    source_snapshot_service = SourceSnapshotService(
        bucket="dev-bucket",
        object_store=store,
    )
    publishing_service = build_publishing_service(
        store=store,
        session=session,
        execution_backend_control_plane=FakeExecutionBackendControlPlane(),
    )
    initial_archive = build_bundle_archive_bytes(harness="pi")
    initial = await create_ready_bundle_snapshot(
        session=session,
        service=source_snapshot_service,
        store=store,
        archive_bytes=initial_archive,
    )
    created = await publishing_service.create_agent(
        session,
        CreateAgentRequest(
            name="support-agent",
            source_snapshot_id=initial.source_snapshot_id,
            manifest=build_manifest(harness="pi"),
            execution_backend_id=DEFAULT_EXECUTION_BACKEND_ID,
        ),
        principal_id="principal_123",
    )

    next_archive = build_bundle_archive_bytes(harness="pi", suffix=b"// v2\n")
    next_snapshot = await create_ready_bundle_snapshot(
        session=session,
        service=source_snapshot_service,
        store=store,
        archive_bytes=next_archive,
    )

    with pytest.raises(
        ExecutionBackendValidationError,
        match="execution_backend_id is required for sdk 'pi'",
    ):
        await publishing_service.publish_agent_version(
            session,
            PublishAgentVersionRequest(
                agent_id=created.agent_id,
                source_snapshot_id=next_snapshot.source_snapshot_id,
                manifest=build_manifest(harness="pi"),
            ),
            principal_id="principal_123",
        )

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_publish_pi_version_allows_manifest_sandbox_without_execution_backend_id() -> (
    None
):
    session, engine, store = await build_session()
    source_snapshot_service = SourceSnapshotService(
        bucket="dev-bucket",
        object_store=store,
    )
    prepared_runtime_builder = InMemoryPreparedRuntimeBuilder()
    publishing_service = build_publishing_service(
        store=store,
        session=session,
        execution_backend_control_plane=FakeExecutionBackendControlPlane(),
        prepared_runtime_builder=prepared_runtime_builder,
    )
    initial_archive = build_bundle_archive_bytes(harness="pi")
    initial = await create_ready_bundle_snapshot(
        session=session,
        service=source_snapshot_service,
        store=store,
        archive_bytes=initial_archive,
    )
    created = await publishing_service.create_agent(
        session,
        CreateAgentRequest(
            name="support-agent",
            source_snapshot_id=initial.source_snapshot_id,
            manifest=build_manifest(harness="pi"),
            execution_backend_id=DEFAULT_EXECUTION_BACKEND_ID,
        ),
        principal_id="principal_123",
    )

    next_archive = build_bundle_archive_bytes(
        harness="pi",
        sandbox={
            "provider": "e2b",
            "provider_api_key_secret": "E2B_PUBLISH_KEY",
        },
        suffix=b"// v2\n",
    )
    next_snapshot = await create_ready_bundle_snapshot(
        session=session,
        service=source_snapshot_service,
        store=store,
        archive_bytes=next_archive,
    )

    published = await publishing_service.publish_agent_version(
        session,
        PublishAgentVersionRequest(
            agent_id=created.agent_id,
            source_snapshot_id=next_snapshot.source_snapshot_id,
            manifest=build_manifest(
                harness="pi",
                sandbox={
                    "provider": "e2b",
                    "provider_api_key_secret": "E2B_PUBLISH_KEY",
                },
            ),
        ),
        principal_id="principal_123",
    )
    version = await session.get(Version, published.version_id)
    prepared_runtime_refs = list(
        (
            await session.execute(
                select(PreparedRuntimeRef).order_by(PreparedRuntimeRef.created_at.asc())
            )
        ).scalars()
    )
    manifest_prepared_runtime = prepared_runtime_builder.get_result(
        version_id=published.version_id,
        execution_backend_id=None,
        provider=ExecutionBackendProvider.E2B,
    )

    assert version is not None
    assert manifest_prepared_runtime is not None
    assert version.execution_backend_id is None
    assert version.runtime_image_ref is None
    assert version.runtime_image_digest is None
    assert version.manifest_json["sandbox"] == {
        "provider": "e2b",
        "provider_api_key_secret": "E2B_PUBLISH_KEY",
    }
    assert version.runtime_metadata_json == {
        "agent_host": {
            "managed_resources": {
                "system_prompt": "You are a managed application test bundle.\n"
            },
            "manifest_sandbox_prepared_runtime": {
                "provider": "e2b",
                "template_id": manifest_prepared_runtime.metadata_json["template_id"],
            },
        }
    }
    assert len(prepared_runtime_refs) == 1
    assert prepared_runtime_refs[0].version_id == created.version_id

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_publish_pi_version_persists_prepared_runtime_ref() -> None:
    session, engine, store = await build_session()
    source_snapshot_service = SourceSnapshotService(
        bucket="dev-bucket",
        object_store=store,
    )
    prepared_runtime_builder = InMemoryPreparedRuntimeBuilder()
    publishing_service = build_publishing_service(
        store=store,
        session=session,
        execution_backend_control_plane=FakeExecutionBackendControlPlane(),
        prepared_runtime_builder=prepared_runtime_builder,
    )
    await seed_execution_backend(session, organization_id="principal_123")

    initial_archive = build_bundle_archive_bytes(harness="pi")
    initial_snapshot = await create_ready_bundle_snapshot(
        session=session,
        service=source_snapshot_service,
        store=store,
        archive_bytes=initial_archive,
    )
    created = await publishing_service.create_agent(
        session,
        CreateAgentRequest(
            name="support-agent",
            source_snapshot_id=initial_snapshot.source_snapshot_id,
            manifest=build_manifest(harness="pi"),
            execution_backend_id="execb_123",
        ),
        principal_id="principal_123",
    )

    next_archive = build_bundle_archive_bytes(harness="pi", suffix=b"// v2\n")
    next_snapshot = await create_ready_bundle_snapshot(
        session=session,
        service=source_snapshot_service,
        store=store,
        archive_bytes=next_archive,
    )
    published = await publishing_service.publish_agent_version(
        session,
        PublishAgentVersionRequest(
            agent_id=created.agent_id,
            source_snapshot_id=next_snapshot.source_snapshot_id,
            manifest=build_manifest(harness="pi"),
            execution_backend_id="execb_123",
        ),
        principal_id="principal_123",
    )

    prepared_runtime_refs = list(
        (
            await session.execute(
                select(PreparedRuntimeRef).order_by(PreparedRuntimeRef.created_at.asc())
            )
        ).scalars()
    )
    latest_version = await session.get(Version, published.version_id)

    assert latest_version is not None
    assert latest_version.execution_backend_id == DEFAULT_EXECUTION_BACKEND_ID
    assert len(prepared_runtime_refs) == 2
    assert prepared_runtime_refs[-1].version_id == published.version_id
    assert (
        prepared_runtime_refs[-1].runtime_image_ref == latest_version.runtime_image_ref
    )
    assert (
        prepared_runtime_refs[-1].prepared_ref
        == prepared_runtime_builder.get_result(
            version_id=published.version_id,
            execution_backend_id=DEFAULT_EXECUTION_BACKEND_ID,
        ).prepared_ref
    )

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_create_pi_agent_cleans_up_prepared_runtime_when_commit_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session, engine, store = await build_session()
    source_snapshot_service = SourceSnapshotService(
        bucket="dev-bucket",
        object_store=store,
    )

    class TrackingPreparedRuntimeBuilder(InMemoryPreparedRuntimeBuilder):
        def __init__(self) -> None:
            super().__init__()
            self.last_result = None

        async def build_prepared_runtime(self, request):  # noqa: ANN001
            result = await super().build_prepared_runtime(request)
            self.last_result = result
            return result

    prepared_runtime_builder = TrackingPreparedRuntimeBuilder()
    publishing_service = build_publishing_service(
        store=store,
        session=session,
        execution_backend_control_plane=FakeExecutionBackendControlPlane(),
        prepared_runtime_builder=prepared_runtime_builder,
    )
    await seed_execution_backend(session, organization_id="principal_123")
    archive_bytes = build_bundle_archive_bytes(harness="pi")
    ready_snapshot = await create_ready_bundle_snapshot(
        session=session,
        service=source_snapshot_service,
        store=store,
        archive_bytes=archive_bytes,
    )

    async def failing_commit() -> None:
        raise RuntimeError("commit exploded")

    monkeypatch.setattr(session, "commit", failing_commit)

    with pytest.raises(RuntimeError, match="commit exploded"):
        await publishing_service.create_agent(
            session,
            CreateAgentRequest(
                name="support-agent",
                source_snapshot_id=ready_snapshot.source_snapshot_id,
                manifest=build_manifest(harness="pi"),
                execution_backend_id="execb_123",
            ),
            principal_id="principal_123",
        )

    assert prepared_runtime_builder.last_result is not None
    assert prepared_runtime_builder.was_deleted(
        execution_backend_id="execb_123",
        prepared_ref=prepared_runtime_builder.last_result.prepared_ref,
    )
    assert list((await session.execute(select(PreparedRuntimeRef))).scalars()) == []
    assert list((await session.execute(select(Version))).scalars()) == []
    assert list((await session.execute(select(Agent))).scalars()) == []

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_create_pi_agent_cleans_up_manifest_prepared_runtime_when_commit_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session, engine, store = await build_session()
    source_snapshot_service = SourceSnapshotService(
        bucket="dev-bucket",
        object_store=store,
    )

    class TrackingPreparedRuntimeBuilder(InMemoryPreparedRuntimeBuilder):
        def __init__(self) -> None:
            super().__init__()
            self.last_result = None

        async def build_prepared_runtime(self, request):  # noqa: ANN001
            result = await super().build_prepared_runtime(request)
            self.last_result = result
            return result

    prepared_runtime_builder = TrackingPreparedRuntimeBuilder()
    publishing_service = build_publishing_service(
        store=store,
        session=session,
        execution_backend_control_plane=FakeExecutionBackendControlPlane(),
        prepared_runtime_builder=prepared_runtime_builder,
    )
    archive_bytes = build_bundle_archive_bytes(
        harness="pi",
        sandbox={
            "provider": "e2b",
            "provider_api_key_secret": "E2B_MANIFEST_KEY",
        },
    )
    ready_snapshot = await create_ready_bundle_snapshot(
        session=session,
        service=source_snapshot_service,
        store=store,
        archive_bytes=archive_bytes,
    )

    async def failing_commit() -> None:
        raise RuntimeError("commit exploded")

    monkeypatch.setattr(session, "commit", failing_commit)

    with pytest.raises(RuntimeError, match="commit exploded"):
        await publishing_service.create_agent(
            session,
            CreateAgentRequest(
                name="support-agent",
                source_snapshot_id=ready_snapshot.source_snapshot_id,
                manifest=build_manifest(
                    harness="pi",
                    sandbox={
                        "provider": "e2b",
                        "provider_api_key_secret": "E2B_MANIFEST_KEY",
                    },
                ),
            ),
            principal_id="principal_123",
        )

    assert prepared_runtime_builder.last_result is not None
    assert prepared_runtime_builder.was_deleted(
        prepared_ref=prepared_runtime_builder.last_result.prepared_ref,
        provider=ExecutionBackendProvider.E2B,
    )
    assert list((await session.execute(select(PreparedRuntimeRef))).scalars()) == []
    assert list((await session.execute(select(Version))).scalars()) == []
    assert list((await session.execute(select(Agent))).scalars()) == []

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_create_pi_agent_cleans_up_runtime_image_when_commit_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session, engine, store = await build_session()
    source_snapshot_service = SourceSnapshotService(
        bucket="dev-bucket",
        object_store=store,
    )

    class TrackingRuntimeImageBuilder(InMemoryRuntimeImageBuilder):
        def __init__(self) -> None:
            super().__init__()
            self.last_result = None

        async def build_runtime_image(self, request):  # noqa: ANN001
            result = await super().build_runtime_image(request)
            self.last_result = result
            return result

    runtime_image_builder = TrackingRuntimeImageBuilder()
    publishing_service = build_publishing_service(
        store=store,
        session=session,
        execution_backend_control_plane=FakeExecutionBackendControlPlane(),
        runtime_image_builder=runtime_image_builder,
    )
    archive_bytes = build_bundle_archive_bytes(harness="pi")
    ready_snapshot = await create_ready_bundle_snapshot(
        session=session,
        service=source_snapshot_service,
        store=store,
        archive_bytes=archive_bytes,
    )

    async def failing_commit() -> None:
        raise RuntimeError("commit exploded")

    monkeypatch.setattr(session, "commit", failing_commit)

    with pytest.raises(RuntimeError, match="commit exploded"):
        await publishing_service.create_agent(
            session,
            CreateAgentRequest(
                name="support-agent",
                source_snapshot_id=ready_snapshot.source_snapshot_id,
                manifest=build_manifest(harness="pi"),
                execution_backend_id=DEFAULT_EXECUTION_BACKEND_ID,
            ),
            principal_id="principal_123",
        )

    assert runtime_image_builder.last_result is not None
    assert runtime_image_builder.was_deleted(
        runtime_image_ref=runtime_image_builder.last_result.runtime_image_ref
    )
    assert list((await session.execute(select(PreparedRuntimeRef))).scalars()) == []
    assert list((await session.execute(select(Version))).scalars()) == []
    assert list((await session.execute(select(Agent))).scalars()) == []

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_create_pi_agent_logs_orphaned_runtime_image_when_cleanup_fails(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    session, engine, store = await build_session()
    source_snapshot_service = SourceSnapshotService(
        bucket="dev-bucket",
        object_store=store,
    )

    class FailingCleanupRuntimeImageBuilder(InMemoryRuntimeImageBuilder):
        async def delete_runtime_image(self, request) -> None:  # noqa: ANN001
            raise RuntimeError("delete exploded")

    runtime_image_builder = FailingCleanupRuntimeImageBuilder()
    publishing_service = build_publishing_service(
        store=store,
        session=session,
        execution_backend_control_plane=FakeExecutionBackendControlPlane(),
        runtime_image_builder=runtime_image_builder,
    )
    archive_bytes = build_bundle_archive_bytes(harness="pi")
    ready_snapshot = await create_ready_bundle_snapshot(
        session=session,
        service=source_snapshot_service,
        store=store,
        archive_bytes=archive_bytes,
    )

    async def failing_commit() -> None:
        raise RuntimeError("commit exploded")

    monkeypatch.setattr(session, "commit", failing_commit)
    caplog.set_level("WARNING")

    with pytest.raises(RuntimeError, match="commit exploded"):
        await publishing_service.create_agent(
            session,
            CreateAgentRequest(
                name="support-agent",
                source_snapshot_id=ready_snapshot.source_snapshot_id,
                manifest=build_manifest(harness="pi"),
                execution_backend_id=DEFAULT_EXECUTION_BACKEND_ID,
            ),
            principal_id="principal_123",
        )

    assert "publish.runtime_image_cleanup_failed" in caplog.text
    assert "publish.runtime_image_orphaned" in caplog.text

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_create_session_pins_current_active_version() -> None:
    session, engine, store = await build_session()
    source_snapshot_service = SourceSnapshotService(
        bucket="dev-bucket", object_store=store
    )
    publishing_service = build_publishing_service(store=store, session=session)
    session_service = SessionService()

    initial_archive = build_bundle_archive_bytes()
    initial = await create_ready_bundle_snapshot(
        session=session,
        service=source_snapshot_service,
        store=store,
        archive_bytes=initial_archive,
    )
    created = await publishing_service.create_agent(
        session,
        CreateAgentRequest(
            name="support-agent",
            source_snapshot_id=initial.source_snapshot_id,
            manifest=build_manifest(),
            execution_backend_id=DEFAULT_EXECUTION_BACKEND_ID,
        ),
        principal_id="principal_123",
    )

    first_session = await session_service.create_session(
        session,
        created.agent_id,
        principal_id="principal_123",
    )

    next_archive = build_bundle_archive_bytes(suffix=b"// v2\n")
    next_snapshot = await create_ready_bundle_snapshot(
        session=session,
        service=source_snapshot_service,
        store=store,
        archive_bytes=next_archive,
    )
    published = await publishing_service.publish_agent_version(
        session,
        PublishAgentVersionRequest(
            agent_id=created.agent_id,
            source_snapshot_id=next_snapshot.source_snapshot_id,
            manifest=build_manifest(),
            execution_backend_id=DEFAULT_EXECUTION_BACKEND_ID,
        ),
        principal_id="principal_123",
    )
    second_session = await session_service.create_session(
        session,
        created.agent_id,
        principal_id="principal_123",
    )

    first_row = await session.get(Session, first_session.id)
    second_row = await session.get(Session, second_session.id)

    assert first_session.version_id == created.version_id
    assert second_session.version_id == published.version_id
    assert first_session.last_message_id is None
    assert first_session.last_message_status is None
    assert first_row is not None
    assert second_row is not None
    assert first_row.version_id == created.version_id
    assert second_row.version_id == published.version_id

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_create_session_rejects_inaccessible_agent() -> None:
    session, engine, store = await build_session()
    source_snapshot_service = SourceSnapshotService(
        bucket="dev-bucket", object_store=store
    )
    publishing_service = build_publishing_service(store=store, session=session)
    session_service = SessionService()

    archive_bytes = build_bundle_archive_bytes()
    initial = await create_ready_bundle_snapshot(
        session=session,
        service=source_snapshot_service,
        store=store,
        archive_bytes=archive_bytes,
    )
    created = await publishing_service.create_agent(
        session,
        CreateAgentRequest(
            name="support-agent",
            source_snapshot_id=initial.source_snapshot_id,
            manifest=build_manifest(),
            execution_backend_id=DEFAULT_EXECUTION_BACKEND_ID,
        ),
        principal_id="principal_123",
    )

    with pytest.raises(AgentAccessError):
        await session_service.create_session(
            session,
            created.agent_id,
            principal_id="principal_456",
        )

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_get_session_returns_the_stored_record() -> None:
    session, engine, store = await build_session()
    source_snapshot_service = SourceSnapshotService(
        bucket="dev-bucket", object_store=store
    )
    publishing_service = build_publishing_service(store=store, session=session)
    session_service = SessionService()

    archive_bytes = build_bundle_archive_bytes()
    initial = await create_ready_bundle_snapshot(
        session=session,
        service=source_snapshot_service,
        store=store,
        archive_bytes=archive_bytes,
    )
    created = await publishing_service.create_agent(
        session,
        CreateAgentRequest(
            name="support-agent",
            source_snapshot_id=initial.source_snapshot_id,
            manifest=build_manifest(),
            execution_backend_id=DEFAULT_EXECUTION_BACKEND_ID,
        ),
        principal_id="principal_123",
    )
    created_session = await session_service.create_session(
        session,
        created.agent_id,
        principal_id="principal_123",
    )

    fetched = await session_service.get_session(
        session,
        created_session.id,
        principal_id="principal_123",
    )

    assert fetched == created_session

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_get_session_rejects_unknown_or_inaccessible_session() -> None:
    session, engine, store = await build_session()
    source_snapshot_service = SourceSnapshotService(
        bucket="dev-bucket", object_store=store
    )
    publishing_service = build_publishing_service(store=store, session=session)
    session_service = SessionService()

    archive_bytes = build_bundle_archive_bytes()
    initial = await create_ready_bundle_snapshot(
        session=session,
        service=source_snapshot_service,
        store=store,
        archive_bytes=archive_bytes,
    )
    created = await publishing_service.create_agent(
        session,
        CreateAgentRequest(
            name="support-agent",
            source_snapshot_id=initial.source_snapshot_id,
            manifest=build_manifest(),
            execution_backend_id=DEFAULT_EXECUTION_BACKEND_ID,
        ),
        principal_id="principal_123",
    )
    created_session = await session_service.create_session(
        session,
        created.agent_id,
        principal_id="principal_123",
    )

    with pytest.raises(SessionNotFoundError):
        await session_service.get_session(
            session,
            "sess_missing",
            principal_id="principal_123",
        )

    with pytest.raises(SessionAccessError):
        await session_service.get_session(
            session,
            created_session.id,
            principal_id="principal_456",
        )

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_inline_publishing_creates_agent_and_persists_ready_snapshot() -> None:
    session, engine, store = await build_session()
    inline_publishing_service = InlineAgentPublishingService(
        session=session,
        source_snapshot_service=SourceSnapshotService(
            bucket="dev-bucket",
            object_store=store,
        ),
        publishing_service=build_publishing_service(store=store, session=session),
    )

    archive_bytes = build_bundle_archive_bytes()
    created = await inline_publishing_service.create_agent(
        CreateInlineAgentRequest(
            name="support-agent",
            manifest=build_manifest(),
            execution_backend_id=DEFAULT_EXECUTION_BACKEND_ID,
            source=InlineSourceBundle(
                archive_bytes=archive_bytes,
                archive_sha256=hashlib.sha256(archive_bytes).hexdigest(),
                size_bytes=len(archive_bytes),
                origin=SourceSnapshotOrigin.CI,
                audit_metadata=SourceSnapshotAuditMetadata(
                    git_commit_sha="deadbeef",
                    ci_provider="github_actions",
                    ci_run_id="42",
                ),
                metadata={
                    "commit_sha": "deadbeef",
                    "github_run_id": "42",
                },
            ),
            runtime_metadata={"language": "python"},
        ),
        principal_id="principal_123",
    )

    agent = await session.get(Agent, created.agent_id)
    version = await session.get(Version, created.version_id)
    snapshots = list((await session.execute(select(SourceSnapshot))).scalars())

    assert agent is not None
    assert version is not None
    assert agent.active_version_id == created.version_id
    assert len(snapshots) == 1
    assert snapshots[0].status is SourceSnapshotStatus.READY
    assert snapshots[0].origin is SourceSnapshotOrigin.CI
    assert snapshots[0].git_commit_sha == "deadbeef"
    assert snapshots[0].ci_provider == "github_actions"
    assert snapshots[0].ci_run_id == "42"

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_inline_publishing_raises_when_snapshot_verification_fails() -> None:
    session, engine, store = await build_session()
    inline_publishing_service = InlineAgentPublishingService(
        session=session,
        source_snapshot_service=SourceSnapshotService(
            bucket="dev-bucket",
            object_store=store,
        ),
        publishing_service=build_publishing_service(store=store, session=session),
    )

    ready_archive = build_bundle_archive_bytes()
    source_snapshot_service = SourceSnapshotService(
        bucket="dev-bucket",
        object_store=store,
    )
    initial = await create_ready_bundle_snapshot(
        session=session,
        service=source_snapshot_service,
        store=store,
        archive_bytes=ready_archive,
    )
    created = await build_publishing_service(
        store=store,
        session=session,
    ).create_agent(
        session,
        CreateAgentRequest(
            name="support-agent",
            source_snapshot_id=initial.source_snapshot_id,
            manifest=build_manifest(),
            execution_backend_id=DEFAULT_EXECUTION_BACKEND_ID,
        ),
        principal_id="principal_123",
    )

    with pytest.raises(SourceSnapshotFinalizeError):
        await inline_publishing_service.publish_agent_version(
            PublishInlineAgentVersionRequest(
                agent_id=created.agent_id,
                manifest=build_manifest(),
                source=InlineSourceBundle(
                    archive_bytes=b"bad",
                    archive_sha256=(
                        "8d969eef6ecad3c29a3a629280e686cf0c3f5d5a86aff3ca12020c923adc6c92"
                    ),
                    size_bytes=6,
                ),
            ),
            principal_id="principal_123",
        )

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_inline_publishing_preflights_agent_before_ingesting_snapshot() -> None:
    session, engine, store = await build_session()
    inline_publishing_service = InlineAgentPublishingService(
        session=session,
        source_snapshot_service=SourceSnapshotService(
            bucket="dev-bucket",
            object_store=store,
        ),
        publishing_service=build_publishing_service(store=store, session=session),
    )

    archive_bytes = build_bundle_archive_bytes()
    with pytest.raises(AgentNotFoundError):
        await inline_publishing_service.publish_agent_version(
            PublishInlineAgentVersionRequest(
                agent_id="agt_missing",
                manifest=build_manifest(),
                source=InlineSourceBundle(
                    archive_bytes=archive_bytes,
                    archive_sha256=hashlib.sha256(archive_bytes).hexdigest(),
                    size_bytes=len(archive_bytes),
                ),
            ),
            principal_id="principal_123",
        )

    snapshots = list((await session.execute(select(SourceSnapshot))).scalars())
    assert snapshots == []
    assert store._objects == {}

    await session.close()
    await engine.dispose()
