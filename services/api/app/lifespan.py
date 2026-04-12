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
    SourceSnapshotService,
)
from agent_host.db import build_async_engine, build_async_session_factory, metadata
from agent_host.execution import (
    CloudBuildRuntimeImageBuilder,
    DefaultExecutionBackendControlPlane,
    E2BPreparedRuntimeBuilder,
    E2BRuntimeSandboxProvider,
    ExecutionBackendResolver,
    GcsObjectStore,
    GoogleKmsCredentialCipher,
    InMemoryPreparedRuntimeBuilder,
    InMemoryRuntimeImageBuilder,
    InMemoryObjectStore,
    InsecureTestCredentialCipher,
    LocalRuntimeSandboxProvider,
    OpenAIAgentsAdapter,
    SessionRuntimeEnvironmentResolver,
    VersionedMessageProcessor,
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
        execution_backend_resolver = ExecutionBackendResolver(
            session_factory,
            cipher=credential_cipher,
        )
        prepared_runtime_builder = _build_prepared_runtime_builder(
            settings,
            backend_resolver=execution_backend_resolver,
        )
        execution_backend_control_plane = DefaultExecutionBackendControlPlane(
            e2b_template=settings.e2b_template
        )

        if settings.app_env == "test":
            async with engine.begin() as connection:
                await connection.run_sync(metadata.create_all)

        sandbox_provider = _build_sandbox_provider(settings)
        message_service = MessageService()
        message_processor = VersionedMessageProcessor(
            session_factory,
            adapter_factories={
                "openai-agents": lambda factory: OpenAIAgentsAdapter(
                    factory,
                    sandbox_provider=sandbox_provider,
                    default_timeout_seconds=settings.sandbox_timeout_seconds,
                )
            },
            runtime_environment_resolver=SessionRuntimeEnvironmentResolver(
                session_factory,
                cipher=credential_cipher,
            ),
        )
        temporal_client = await create_temporal_client(
            settings,
            in_memory_signal_handler=build_in_memory_session_signal_handler(
                session_factory=session_factory,
                message_service=message_service,
                processor=message_processor,
            ),
        )
        if isinstance(temporal_client, DisabledTemporalClient):
            logger.warning(
                "service.temporal_disabled",
                extra={"app_env": settings.app_env},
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
        app.state.message_processor = message_processor
        app.state.session_service = SessionService()
        logger.info(
            "service.startup",
            extra={
                "app_env": settings.app_env,
                "api_prefix": PUBLIC_API_PREFIX,
                "credential_encryption_configured": (
                    settings.credential_encryption_configured
                ),
                "file_bucket": settings.file_bucket,
                "file_upload_max_size_bytes": settings.file_upload_max_size_bytes,
                "sandbox_timeout_seconds": settings.sandbox_timeout_seconds,
                "runtime_image_repository_url": settings.runtime_image_repository_url,
                "source_snapshot_store_backend": settings.source_snapshot_store_backend,
                "source_snapshot_bucket": settings.source_snapshot_bucket,
                "supabase_configured": settings.supabase_configured,
                "temporal_configured": settings.temporal_configured,
                "temporal_task_queue": settings.temporal_task_queue,
            },
        )
        yield
        await engine.dispose()
        if settings.app_env == "test":
            await asyncio.sleep(0)
        logger.info("service.shutdown", extra={"app_env": settings.app_env})

    return lifespan


def _build_engine(settings: Settings) -> AsyncEngine:
    if settings.app_env == "test":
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
    if settings.app_env == "test":
        return InsecureTestCredentialCipher()
    if settings.credentials_kms_key_name is None:
        raise RuntimeError("CREDENTIALS_KMS_KEY_NAME is not configured.")
    if settings.credentials_kms_key_name.startswith("test-kms://"):
        return InsecureTestCredentialCipher(settings.credentials_kms_key_name)
    from google.cloud import kms

    return GoogleKmsCredentialCipher(
        settings.credentials_kms_key_name,
        client=kms.KeyManagementServiceClient(),
    )


def _build_runtime_image_builder(settings: Settings):
    if settings.app_env == "test":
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
    if settings.app_env == "test":
        return InMemoryPreparedRuntimeBuilder()
    if settings.prepared_runtime_registry_service_account_json is None:
        raise RuntimeError(
            "PREPARED_RUNTIME_REGISTRY_SERVICE_ACCOUNT_JSON is not configured."
        )
    return E2BPreparedRuntimeBuilder(
        backend_resolver=backend_resolver,
        registry_service_account_json=(
            settings.prepared_runtime_registry_service_account_json
        ),
    )


def _build_sandbox_provider(settings: Settings):
    if settings.app_env == "test":
        return LocalRuntimeSandboxProvider()
    return E2BRuntimeSandboxProvider(template=settings.e2b_template)
