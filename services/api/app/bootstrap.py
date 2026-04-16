"""Dependency construction helpers for the API service."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from fastapi import FastAPI
from google.cloud import kms, storage
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import StaticPool

from agent_host.application import (
    AgentPublishingService,
    ExecutionBackendService,
    FileService,
    MessageService,
    OrganizationCredentialService,
    OrganizationService,
    SessionService,
    StorageBindingService,
    SourceSnapshotService,
)
from agent_host.db import build_async_engine, build_async_session_factory, metadata
from agent_host.execution import (
    CloudBuildRuntimeImageBuilder,
    DefaultExecutionBackendControlPlane,
    E2BPreparedRuntimeBuilder,
    ExecutionBackendResolver,
    GcsObjectStore,
    GoogleKmsCredentialCipher,
    InMemoryObjectStore,
    InMemoryPreparedRuntimeBuilder,
    InMemoryRuntimeImageBuilder,
    InsecureTestCredentialCipher,
    OrganizationCredentialResolver,
    SessionRuntimeEnvironmentResolver,
)
from app.auth import SupabaseJwtVerifier
from app.settings import Settings
from app.temporal import build_in_memory_session_signal_handler, create_temporal_client


@dataclass(slots=True)
class ApiDependencies:
    """Resolved API dependencies attached to FastAPI app state."""

    engine: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]
    temporal_client: Any
    object_store: InMemoryObjectStore | GcsObjectStore
    supabase_jwt_verifier: SupabaseJwtVerifier | None
    runtime_image_builder: CloudBuildRuntimeImageBuilder | InMemoryRuntimeImageBuilder
    prepared_runtime_builder: E2BPreparedRuntimeBuilder | InMemoryPreparedRuntimeBuilder
    source_snapshot_service: SourceSnapshotService
    file_service: FileService
    agent_publishing_service: AgentPublishingService
    organization_service: OrganizationService
    organization_credential_service: OrganizationCredentialService
    execution_backend_service: ExecutionBackendService
    message_service: MessageService
    storage_binding_service: StorageBindingService
    session_service: SessionService


async def build_api_dependencies(settings: Settings) -> ApiDependencies:
    """Construct long-lived API dependencies from application settings."""
    engine = build_engine(settings)
    session_factory = build_async_session_factory(engine)
    object_store = build_object_store(settings)
    credential_cipher = build_credential_cipher(settings)
    runtime_image_builder = build_runtime_image_builder(settings)
    organization_credential_resolver = OrganizationCredentialResolver(
        session_factory,
        cipher=credential_cipher,
    )
    execution_backend_resolver = ExecutionBackendResolver(
        session_factory,
        cipher=credential_cipher,
        credential_resolver=organization_credential_resolver,
    )
    prepared_runtime_builder = build_prepared_runtime_builder(
        settings,
        backend_resolver=execution_backend_resolver,
    )
    execution_backend_control_plane = DefaultExecutionBackendControlPlane(
        credential_resolver=organization_credential_resolver,
        e2b_template=settings.e2b_template,
    )
    message_service = MessageService()
    runtime_environment_resolver = SessionRuntimeEnvironmentResolver(
        session_factory,
        credential_resolver=organization_credential_resolver,
    )
    temporal_client = await create_temporal_client(
        settings,
        in_memory_signal_handler=build_in_memory_session_signal_handler(
            session_factory=session_factory,
            message_service=message_service,
            runtime_environment_resolver=runtime_environment_resolver,
        ),
    )

    return ApiDependencies(
        engine=engine,
        session_factory=session_factory,
        temporal_client=temporal_client,
        object_store=object_store,
        supabase_jwt_verifier=(
            SupabaseJwtVerifier(settings) if settings.supabase_configured else None
        ),
        runtime_image_builder=runtime_image_builder,
        prepared_runtime_builder=prepared_runtime_builder,
        source_snapshot_service=SourceSnapshotService(
            bucket=settings.source_snapshot_bucket,
            object_store=object_store,
        ),
        file_service=FileService(
            bucket=settings.file_bucket,
            object_store=object_store,
            max_size_bytes=settings.file_upload_max_size_bytes,
        ),
        agent_publishing_service=AgentPublishingService(
            object_store=object_store,
            execution_backend_control_plane=execution_backend_control_plane,
            organization_credential_resolver=organization_credential_resolver,
            runtime_image_builder=runtime_image_builder,
            prepared_runtime_builder=prepared_runtime_builder,
        ),
        organization_service=OrganizationService(),
        organization_credential_service=OrganizationCredentialService(
            cipher=credential_cipher
        ),
        execution_backend_service=ExecutionBackendService(
            cipher=credential_cipher,
            control_plane=execution_backend_control_plane,
        ),
        message_service=message_service,
        storage_binding_service=StorageBindingService(
            credential_resolver=organization_credential_resolver,
        ),
        session_service=SessionService(
            credential_resolver=organization_credential_resolver,
        ),
    )


def apply_app_state(
    app: FastAPI,
    *,
    settings: Settings,
    dependencies: ApiDependencies,
) -> None:
    """Attach resolved dependencies to FastAPI state."""
    app.state.settings = settings
    app.state.db_engine = dependencies.engine
    app.state.db_session_factory = dependencies.session_factory
    app.state.temporal_client = dependencies.temporal_client
    app.state.source_snapshot_object_store = dependencies.object_store
    app.state.file_object_store = dependencies.object_store
    app.state.supabase_jwt_verifier = dependencies.supabase_jwt_verifier
    app.state.runtime_image_builder = dependencies.runtime_image_builder
    app.state.prepared_runtime_builder = dependencies.prepared_runtime_builder
    app.state.source_snapshot_service = dependencies.source_snapshot_service
    app.state.file_service = dependencies.file_service
    app.state.agent_publishing_service = dependencies.agent_publishing_service
    app.state.organization_service = dependencies.organization_service
    app.state.organization_credential_service = (
        dependencies.organization_credential_service
    )
    app.state.execution_backend_service = dependencies.execution_backend_service
    app.state.message_service = dependencies.message_service
    app.state.storage_binding_service = dependencies.storage_binding_service
    app.state.session_service = dependencies.session_service


def build_engine(settings: Settings) -> AsyncEngine:
    """Construct the shared database engine for the API service."""
    if settings.database_backend == "sqlite_memory":
        return create_async_engine(
            "sqlite+aiosqlite:///:memory:",
            poolclass=StaticPool,
        )
    return build_async_engine()


async def initialize_database_if_needed(
    settings: Settings,
    *,
    engine: AsyncEngine,
) -> None:
    """Create tables for in-memory test databases."""
    if settings.database_backend != "sqlite_memory":
        return
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)


def build_object_store(settings: Settings) -> InMemoryObjectStore | GcsObjectStore:
    """Construct the source snapshot and file object store."""
    if settings.source_snapshot_store_backend == "memory":
        return InMemoryObjectStore()
    return GcsObjectStore(
        client=storage.Client(),
        upload_url_ttl=timedelta(
            seconds=settings.source_snapshot_upload_url_ttl_seconds
        ),
    )


def build_credential_cipher(
    settings: Settings,
) -> InsecureTestCredentialCipher | GoogleKmsCredentialCipher:
    """Construct the credential cipher backend."""
    if settings.credentials_cipher_backend == "insecure":
        return InsecureTestCredentialCipher()
    if settings.credentials_kms_key_name is None:
        raise RuntimeError("CREDENTIALS_KMS_KEY_NAME is not configured.")
    return GoogleKmsCredentialCipher(
        settings.credentials_kms_key_name,
        client=kms.KeyManagementServiceClient(),
    )


def build_runtime_image_builder(
    settings: Settings,
) -> CloudBuildRuntimeImageBuilder | InMemoryRuntimeImageBuilder:
    """Construct the runtime image builder."""
    if settings.runtime_image_builder_backend == "memory":
        repository_url = settings.runtime_image_repository_url or (
            "us-central1-docker.pkg.dev/test-project/agent-host"
        )
        return InMemoryRuntimeImageBuilder(repository_url=repository_url)
    if settings.runtime_image_repository_url is None:
        raise RuntimeError("RUNTIME_IMAGE_REPOSITORY_URL is not configured.")
    if settings.runtime_image_build_service_account_email is None:
        raise RuntimeError(
            "RUNTIME_IMAGE_BUILD_SERVICE_ACCOUNT_EMAIL is not configured."
        )
    return CloudBuildRuntimeImageBuilder(
        repository_url=settings.runtime_image_repository_url,
        build_service_account_email=settings.runtime_image_build_service_account_email,
        build_timeout_seconds=settings.runtime_image_build_timeout_seconds,
    )


def build_prepared_runtime_builder(
    settings: Settings,
    *,
    backend_resolver: ExecutionBackendResolver,
) -> E2BPreparedRuntimeBuilder | InMemoryPreparedRuntimeBuilder:
    """Construct the prepared runtime builder."""
    if settings.runtime_image_builder_backend == "memory":
        return InMemoryPreparedRuntimeBuilder()
    return E2BPreparedRuntimeBuilder(
        backend_resolver=backend_resolver,
        registry_service_account_json=(
            settings.prepared_runtime_registry_service_account_json
        ),
    )
