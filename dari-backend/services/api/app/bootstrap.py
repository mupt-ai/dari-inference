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
    AdminService,
    AgentPublishingService,
    AgentWebhookService,
    BillingService,
    CostEventService,
    EvalService,
    FileService,
    MessageService,
    OrganizationCredentialService,
    OrganizationService,
    ModelRouterService,
    RoutingRequestLogService,
    bootstrap_default_router_model_catalog,
    SessionBatchService,
    SessionService,
    StorageBindingService,
    SourceSnapshotService,
    StripeSdkCheckoutClient,
    WorkspaceArchiveService,
    UrlLibWebhookHttpDispatcher,
)
from agent_host.db import build_async_engine, build_async_session_factory, metadata
from agent_host.domain import ExecutionBackendProvider
from agent_host.execution import (
    CostEventRepository,
    E2BPreparedRuntimeBuilder,
    GcsObjectStore,
    GoogleKmsCredentialCipher,
    FileSystemObjectStore,
    InMemoryObjectStore,
    InMemoryPreparedRuntimeBuilder,
    InsecureTestCredentialCipher,
    LocalSessionSandboxBackend,
    ManagedCredentialResolver,
    ManagedKeyConfig,
    ModalPreparedRuntimeBuilder,
    ModalSessionSandboxBackend,
    OrganizationCredentialResolver,
    E2BSessionSandboxBackend,
    PreparedRuntimeBuilder,
    PreparedRuntimeBuilderRegistry,
    RoutingUsageRecorder,
    SessionRuntimeEnvironmentResolver,
    SessionSandboxBackendRegistry,
    SessionSandboxManager,
)
from app.auth import SupabaseJwtVerifier
from app.settings import Settings
from app.invitation_emails import build_organization_invitation_email_sender
from app.temporal import build_in_memory_session_signal_handler, create_temporal_client


@dataclass(slots=True)
class ApiDependencies:
    engine: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]
    temporal_client: Any
    object_store: InMemoryObjectStore | FileSystemObjectStore | GcsObjectStore
    supabase_jwt_verifier: SupabaseJwtVerifier | None
    prepared_runtime_builder: PreparedRuntimeBuilder
    source_snapshot_service: SourceSnapshotService
    file_service: FileService
    agent_publishing_service: AgentPublishingService
    agent_webhook_service: AgentWebhookService
    organization_service: OrganizationService
    organization_credential_service: OrganizationCredentialService
    model_router_service: ModelRouterService
    routing_request_log_service: RoutingRequestLogService | None
    eval_service: EvalService
    message_service: MessageService
    storage_binding_service: StorageBindingService
    session_service: SessionService
    session_batch_service: SessionBatchService
    cost_event_service: CostEventService
    routing_usage_recorder: RoutingUsageRecorder
    admin_service: AdminService
    billing_service: BillingService
    workspace_archive_service: WorkspaceArchiveService


async def build_api_dependencies(settings: Settings) -> ApiDependencies:
    engine = build_engine(settings)
    session_factory = build_async_session_factory(engine)
    object_store = build_object_store(settings)
    credential_cipher = build_credential_cipher(settings)
    organization_credential_resolver = OrganizationCredentialResolver(
        session_factory,
        cipher=credential_cipher,
    )
    managed_credential_resolver = ManagedCredentialResolver(
        organization_credential_resolver,
        ManagedKeyConfig(
            openrouter_api_key=settings.openrouter_api_key,
            openai_api_key=settings.openai_api_key,
            anthropic_api_key=settings.anthropic_api_key,
            e2b_api_key=settings.e2b_api_key,
            modal_token=settings.modal_token,
        ),
    )
    prepared_runtime_builder = build_prepared_runtime_builder(settings)
    cost_event_service = CostEventService()
    billing_service = build_billing_service(settings)
    agent_webhook_service = AgentWebhookService(
        credential_cipher=credential_cipher,
        dispatcher=UrlLibWebhookHttpDispatcher(
            allow_private_networks=not settings.is_prod,
            require_https=settings.is_prod,
        ),
        public_api_base_url=settings.public_api_base_url,
        session_factory=session_factory,
    )
    message_service = MessageService(
        cost_event_service,
        lifecycle_webhook_service=agent_webhook_service,
    )
    session_service = SessionService(
        credential_resolver=organization_credential_resolver,
        credential_cipher=credential_cipher,
    )
    runtime_environment_resolver = SessionRuntimeEnvironmentResolver(
        session_factory,
        credential_resolver=managed_credential_resolver,
        credential_cipher=credential_cipher,
    )
    source_snapshot_bucket = settings.source_snapshot_bucket or "source-snapshots"
    session_sandbox_manager = SessionSandboxManager(
        session_factory,
        object_store=object_store,
        source_snapshot_bucket=source_snapshot_bucket,
        credential_resolver=managed_credential_resolver,
        backend_registry=SessionSandboxBackendRegistry(
            {
                ExecutionBackendProvider.E2B: (
                    LocalSessionSandboxBackend(
                        root_dir=settings.local_runtime_sandbox_root
                    )
                    if settings.session_sandbox_backend == "local"
                    else E2BSessionSandboxBackend()
                ),
                ExecutionBackendProvider.MODAL: (
                    LocalSessionSandboxBackend(
                        root_dir=settings.local_runtime_sandbox_root
                    )
                    if settings.session_sandbox_backend == "local"
                    else ModalSessionSandboxBackend()
                ),
            }
        ),
        sandbox_timeout_seconds=settings.sandbox_timeout_seconds,
        max_source_snapshot_archive_size_bytes=settings.source_snapshot_max_size_bytes,
    )
    temporal_client = await create_temporal_client(
        settings,
        in_memory_signal_handler=build_in_memory_session_signal_handler(
            session_factory=session_factory,
            message_service=message_service,
            runtime_environment_resolver=runtime_environment_resolver,
        ),
    )
    organization_service = OrganizationService(
        invitation_email_sender=build_organization_invitation_email_sender(settings),
    )

    return ApiDependencies(
        engine=engine,
        session_factory=session_factory,
        temporal_client=temporal_client,
        object_store=object_store,
        supabase_jwt_verifier=(
            SupabaseJwtVerifier(settings) if settings.supabase_configured else None
        ),
        prepared_runtime_builder=prepared_runtime_builder,
        source_snapshot_service=SourceSnapshotService(
            bucket=settings.source_snapshot_bucket,
            object_store=object_store,
            max_archive_size_bytes=settings.source_snapshot_max_size_bytes,
        ),
        file_service=FileService(
            bucket=settings.file_bucket,
            object_store=object_store,
            max_size_bytes=settings.file_upload_max_size_bytes,
        ),
        agent_publishing_service=AgentPublishingService(
            object_store=object_store,
            organization_credential_resolver=managed_credential_resolver,
            prepared_runtime_builder=prepared_runtime_builder,
            max_source_snapshot_archive_size_bytes=(
                settings.source_snapshot_max_size_bytes
            ),
        ),
        agent_webhook_service=agent_webhook_service,
        organization_service=organization_service,
        organization_credential_service=OrganizationCredentialService(
            cipher=credential_cipher
        ),
        model_router_service=ModelRouterService(
            cipher=credential_cipher,
            organization_service=organization_service,
            managed_key_resolver=managed_credential_resolver,
            object_store=object_store,
        ),
        routing_request_log_service=(
            RoutingRequestLogService(
                object_store=object_store,
                bucket=settings.routing_log_bucket,
            )
            if settings.routing_log_bucket
            else None
        ),
        eval_service=EvalService(),
        message_service=message_service,
        storage_binding_service=StorageBindingService(
            credential_resolver=organization_credential_resolver,
        ),
        session_service=session_service,
        session_batch_service=SessionBatchService(
            session_service=session_service,
            message_service=message_service,
            lifecycle_webhook_service=agent_webhook_service,
        ),
        cost_event_service=cost_event_service,
        routing_usage_recorder=RoutingUsageRecorder(
            CostEventRepository(session_factory)
        ),
        admin_service=AdminService(),
        billing_service=billing_service,
        workspace_archive_service=WorkspaceArchiveService(
            session_sandbox_manager=session_sandbox_manager,
            timeout_seconds=settings.sandbox_timeout_seconds,
        ),
    )


def apply_app_state(
    app: FastAPI,
    *,
    settings: Settings,
    dependencies: ApiDependencies,
) -> None:
    app.state.settings = settings
    app.state.db_engine = dependencies.engine
    app.state.db_session_factory = dependencies.session_factory
    app.state.temporal_client = dependencies.temporal_client
    app.state.object_store = dependencies.object_store
    app.state.supabase_jwt_verifier = dependencies.supabase_jwt_verifier
    app.state.prepared_runtime_builder = dependencies.prepared_runtime_builder
    app.state.source_snapshot_service = dependencies.source_snapshot_service
    app.state.file_service = dependencies.file_service
    app.state.agent_publishing_service = dependencies.agent_publishing_service
    app.state.agent_webhook_service = dependencies.agent_webhook_service
    app.state.organization_service = dependencies.organization_service
    app.state.organization_credential_service = (
        dependencies.organization_credential_service
    )
    app.state.model_router_service = dependencies.model_router_service
    app.state.routing_request_log_service = dependencies.routing_request_log_service
    app.state.eval_service = dependencies.eval_service
    app.state.message_service = dependencies.message_service
    app.state.storage_binding_service = dependencies.storage_binding_service
    app.state.session_service = dependencies.session_service
    app.state.session_batch_service = dependencies.session_batch_service
    app.state.cost_event_service = dependencies.cost_event_service
    app.state.routing_usage_recorder = dependencies.routing_usage_recorder
    app.state.admin_service = dependencies.admin_service
    app.state.billing_service = dependencies.billing_service
    app.state.workspace_archive_service = dependencies.workspace_archive_service


def build_engine(settings: Settings) -> AsyncEngine:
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
    if settings.database_backend != "sqlite_memory":
        return
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    session_factory = build_async_session_factory(engine)
    async with session_factory() as session:
        seeded = await bootstrap_default_router_model_catalog(session)
        if seeded:
            await session.commit()


def build_object_store(
    settings: Settings,
) -> InMemoryObjectStore | FileSystemObjectStore | GcsObjectStore:
    if settings.source_snapshot_store_backend == "memory":
        return InMemoryObjectStore(upload_base_url=settings.public_api_base_url)
    if settings.source_snapshot_store_backend == "filesystem":
        return FileSystemObjectStore(
            root=settings.source_snapshot_filesystem_root,
            upload_base_url=settings.public_api_base_url,
        )
    return GcsObjectStore(
        client=storage.Client(),
        upload_url_ttl=timedelta(
            seconds=settings.source_snapshot_upload_url_ttl_seconds
        ),
    )


def build_billing_service(settings: Settings) -> BillingService:
    stripe_client = None
    if settings.stripe_secret_key is not None:
        if settings.stripe_webhook_secret is None:
            raise ValueError(
                "STRIPE_WEBHOOK_SECRET is required when STRIPE_SECRET_KEY is set."
            )
        stripe_client = StripeSdkCheckoutClient(
            secret_key=settings.stripe_secret_key,
            webhook_secret=settings.stripe_webhook_secret,
        )
    return BillingService(
        stripe_client=stripe_client,
        web_app_url=settings.web_app_url,
        monthly_subscription_price_id=settings.stripe_monthly_subscription_price_id,
    )


def build_credential_cipher(
    settings: Settings,
) -> InsecureTestCredentialCipher | GoogleKmsCredentialCipher:
    if settings.credentials_cipher_backend == "insecure":
        return InsecureTestCredentialCipher()
    if settings.credentials_kms_key_name is None:
        raise RuntimeError("CREDENTIALS_KMS_KEY_NAME is not configured.")
    return GoogleKmsCredentialCipher(
        settings.credentials_kms_key_name,
        client=kms.KeyManagementServiceClient(),
    )


def build_prepared_runtime_builder(settings: Settings) -> PreparedRuntimeBuilder:
    if settings.prepared_runtime_builder_backend == "memory":
        return InMemoryPreparedRuntimeBuilder()
    if settings.prepared_runtime_builder_backend == "modal":
        return ModalPreparedRuntimeBuilder()
    if settings.prepared_runtime_builder_backend == "e2b":
        return E2BPreparedRuntimeBuilder()
    return PreparedRuntimeBuilderRegistry(
        {
            ExecutionBackendProvider.E2B: E2BPreparedRuntimeBuilder(),
            ExecutionBackendProvider.MODAL: ModalPreparedRuntimeBuilder(),
        }
    )
