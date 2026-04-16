"""Application lifespan for startup and shutdown behavior."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import AsyncIterator

from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine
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
    InMemoryPreparedRuntimeBuilder,
    InMemoryRuntimeImageBuilder,
    InMemoryObjectStore,
    InsecureTestCredentialCipher,
    OrganizationCredentialResolver,
    SessionRuntimeEnvironmentResolver,
)
from app.auth import SupabaseJwtVerifier
from app.constants import PUBLIC_API_PREFIX
from app.settings import Settings
from app.temporal import (
    DisabledTemporalClient,
    build_in_memory_session_signal_handler,
    create_temporal_client,
)

logger = logging.getLogger(__name__)


def create_lifespan(settings: Settings):
    """Build a lifespan handler bound to the resolved application settings."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = _build_engine(settings)
        session_factory = build_async_session_factory(engine)
        object_store = _build_object_store(settings)
        credential_cipher = _build_credential_cipher(settings)
        runtime_image_builder = _build_runtime_image_builder(settings)
        organization_credential_resolver = OrganizationCredentialResolver(
            session_factory,
            cipher=credential_cipher,
        )
        execution_backend_resolver = ExecutionBackendResolver(
            session_factory,
            cipher=credential_cipher,
            credential_resolver=organization_credential_resolver,
        )
        prepared_runtime_builder = _build_prepared_runtime_builder(
            settings,
            backend_resolver=execution_backend_resolver,
        )
        execution_backend_control_plane = DefaultExecutionBackendControlPlane(
            credential_resolver=organization_credential_resolver,
            e2b_template=settings.e2b_template,
        )

        if settings.database_backend == "sqlite_memory":
            async with engine.begin() as connection:
                await connection.run_sync(metadata.create_all)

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
        if isinstance(temporal_client, DisabledTemporalClient):
            logger.warning(
                "service.temporal_disabled",
                extra={"temporal_client_backend": settings.temporal_client_backend},
            )

        app.state.settings = settings
        app.state.db_engine = engine
        app.state.db_session_factory = session_factory
        app.state.temporal_client = temporal_client
        app.state.source_snapshot_object_store = object_store
        app.state.supabase_jwt_verifier = (
            SupabaseJwtVerifier(settings) if settings.supabase_configured else None
        )
        app.state.runtime_image_builder = runtime_image_builder
        app.state.prepared_runtime_builder = prepared_runtime_builder
        app.state.file_object_store = object_store
        app.state.source_snapshot_service = SourceSnapshotService(
            bucket=settings.source_snapshot_bucket,
            object_store=object_store,
        )
        app.state.file_service = FileService(
            bucket=settings.file_bucket,
            object_store=object_store,
            max_size_bytes=settings.file_upload_max_size_bytes,
        )
        app.state.agent_publishing_service = AgentPublishingService(
            object_store=object_store,
            execution_backend_control_plane=execution_backend_control_plane,
            organization_credential_resolver=organization_credential_resolver,
            runtime_image_builder=runtime_image_builder,
            prepared_runtime_builder=prepared_runtime_builder,
        )
        app.state.organization_service = OrganizationService()
        app.state.organization_credential_service = OrganizationCredentialService(
            cipher=credential_cipher
        )
        app.state.execution_backend_service = ExecutionBackendService(
            cipher=credential_cipher,
            control_plane=execution_backend_control_plane,
        )
        app.state.message_service = message_service
        app.state.storage_binding_service = StorageBindingService(
            credential_resolver=organization_credential_resolver,
        )
        app.state.session_service = SessionService(
            deploy_environment=settings.deploy_environment,
        )
        logger.info(
            "service.startup",
            extra={
                "api_prefix": PUBLIC_API_PREFIX,
                "credential_encryption_configured": (
                    settings.credential_encryption_configured
                ),
                "credentials_cipher_backend": settings.credentials_cipher_backend,
                "database_backend": settings.database_backend,
                "deploy_environment": settings.deploy_environment.value,
                "file_bucket": settings.file_bucket,
                "file_upload_max_size_bytes": settings.file_upload_max_size_bytes,
                "reload": settings.reload,
                "runtime_image_builder_backend": (
                    settings.runtime_image_builder_backend
                ),
                "sandbox_timeout_seconds": settings.sandbox_timeout_seconds,
                "runtime_image_repository_url": settings.runtime_image_repository_url,
                "source_snapshot_store_backend": settings.source_snapshot_store_backend,
                "source_snapshot_bucket": settings.source_snapshot_bucket,
                "supabase_configured": settings.supabase_configured,
                "temporal_client_backend": settings.temporal_client_backend,
                "temporal_configured": settings.temporal_configured,
                "temporal_task_queue": settings.temporal_task_queue,
            },
        )
        yield
        await engine.dispose()
        if (
            settings.database_backend == "sqlite_memory"
            or settings.temporal_client_backend == "in_memory"
        ):
            await asyncio.sleep(0)
        logger.info(
            "service.shutdown",
            extra={
                "database_backend": settings.database_backend,
                "temporal_client_backend": settings.temporal_client_backend,
            },
        )

    return lifespan


def _build_engine(settings: Settings) -> AsyncEngine:
    if settings.database_backend == "sqlite_memory":
        return create_async_engine(
            "sqlite+aiosqlite:///:memory:",
            poolclass=StaticPool,
        )
    return build_async_engine()


def _build_object_store(settings: Settings):
    if settings.source_snapshot_store_backend == "memory":
        return InMemoryObjectStore()
    from google.cloud import storage

    return GcsObjectStore(
        client=storage.Client(),
        upload_url_ttl=timedelta(
            seconds=settings.source_snapshot_upload_url_ttl_seconds
        ),
    )


def _build_credential_cipher(settings: Settings):
    if settings.credentials_cipher_backend == "insecure":
        return InsecureTestCredentialCipher()
    if settings.credentials_kms_key_name is None:
        raise RuntimeError("CREDENTIALS_KMS_KEY_NAME is not configured.")
    from google.cloud import kms

    return GoogleKmsCredentialCipher(
        settings.credentials_kms_key_name,
        client=kms.KeyManagementServiceClient(),
    )


def _build_runtime_image_builder(settings: Settings):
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


def _build_prepared_runtime_builder(
    settings: Settings,
    *,
    backend_resolver: ExecutionBackendResolver,
):
    if settings.runtime_image_builder_backend == "memory":
        return InMemoryPreparedRuntimeBuilder()
    return E2BPreparedRuntimeBuilder(
        backend_resolver=backend_resolver,
        registry_service_account_json=(
            settings.prepared_runtime_registry_service_account_json
        ),
    )
