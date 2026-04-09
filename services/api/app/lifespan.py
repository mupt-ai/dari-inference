"""Application lifespan for startup and shutdown behavior."""

from __future__ import annotations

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
    FileService,
    MessageProcessingResult,
    MessageService,
    OrganizationCredentialService,
    SESSION_WORKFLOW_WAKE_SIGNAL,
    OrganizationService,
    SessionService,
    SourceSnapshotService,
    parse_session_workflow_id,
)
from agent_host.db import build_async_engine, build_async_session_factory, metadata
from agent_host.execution import (
    E2BRuntimeSandboxProvider,
    GcsObjectStore,
    GoogleKmsCredentialCipher,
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
    InMemoryTemporalClient,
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

        if settings.app_env == "test":
            async with engine.begin() as connection:
                await connection.run_sync(metadata.create_all)

        temporal_client = await create_temporal_client(settings)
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
        sandbox_provider = _build_sandbox_provider(settings)
        app.state.agent_publishing_service = AgentPublishingService()
        app.state.organization_service = OrganizationService()
        app.state.organization_credential_service = OrganizationCredentialService(
            cipher=credential_cipher
        )
        app.state.message_service = MessageService()
        app.state.message_processor = VersionedMessageProcessor(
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
        app.state.session_service = SessionService()
        if isinstance(temporal_client, InMemoryTemporalClient):
            temporal_client.set_signal_handler(
                _build_in_memory_signal_handler(app, session_factory)
            )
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
                "source_snapshot_store_backend": settings.source_snapshot_store_backend,
                "source_snapshot_bucket": settings.source_snapshot_bucket,
                "supabase_configured": settings.supabase_configured,
                "temporal_configured": settings.temporal_configured,
                "temporal_task_queue": settings.temporal_task_queue,
            },
        )
        yield
        await engine.dispose()
        logger.info("service.shutdown", extra={"app_env": settings.app_env})

    return lifespan


def _build_in_memory_signal_handler(
    app: FastAPI,
    session_factory,
):
    async def handle_signal(
        workflow_id: str, signal_name: str, signal_arg: object
    ) -> None:
        del signal_arg
        if signal_name != SESSION_WORKFLOW_WAKE_SIGNAL:
            return
        session_id = parse_session_workflow_id(workflow_id)
        message_service: MessageService = app.state.message_service
        processor: VersionedMessageProcessor = app.state.message_processor

        while True:
            async with session_factory() as session:
                message = await message_service.start_next_queued_message(
                    session,
                    session_id=session_id,
                )
            if message is None:
                return

            try:
                result = await processor(message)
            except Exception as exc:  # pragma: no cover - defensive fallback
                result = MessageProcessingResult(
                    status="failed",
                    output={"error": {"message": str(exc)}},
                )

            async with session_factory() as session:
                await message_service.complete_processed_message(
                    session,
                    session_id=session_id,
                    message_id=message.id,
                    result=result,
                )

    return handle_signal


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
    return GcsObjectStore(
        upload_url_ttl=timedelta(
            seconds=settings.source_snapshot_upload_url_ttl_seconds
        )
    )


def _build_credential_cipher(settings: Settings):
    if settings.app_env == "test":
        return InsecureTestCredentialCipher()
    if settings.credentials_kms_key_name is None:
        raise RuntimeError("CREDENTIALS_KMS_KEY_NAME is not configured.")
    if settings.credentials_kms_key_name.startswith("test-kms://"):
        return InsecureTestCredentialCipher(settings.credentials_kms_key_name)
    return GoogleKmsCredentialCipher(settings.credentials_kms_key_name)


def _build_sandbox_provider(settings: Settings):
    if settings.app_env == "test":
        return LocalRuntimeSandboxProvider()
    return E2BRuntimeSandboxProvider(template=settings.e2b_template)
