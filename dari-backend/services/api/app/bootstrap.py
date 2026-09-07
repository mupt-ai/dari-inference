"""Dependency construction helpers for the API service."""

from __future__ import annotations

from dataclasses import dataclass
from fastapi import FastAPI
from google.cloud import kms, storage
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import StaticPool

from agent_host.application import (
    AdminService,
    BillingService,
    CostEventService,
    EvalService,
    OrganizationCredentialOAuthService,
    OrganizationCredentialService,
    OrganizationService,
    ModelRouterService,
    RoutingActivityService,
    RoutingBillingAdmissionService,
    RoutingBillingService,
    RoutingConversationService,
    RoutingConversationTitleService,
    RoutingRequestLogService,
    StripeSdkCheckoutClient,
)
from agent_host.application.cloud_tasks import CloudTaskQueue, CloudTasksGateway
from agent_host.application.routing_billing_tasks import RoutingBillingTaskCoordinator
from agent_host.db import build_async_engine, build_async_session_factory, metadata
from agent_host.execution import (
    CostEventRepository,
    GcsObjectStore,
    GoogleKmsCredentialCipher,
    FileSystemObjectStore,
    InMemoryObjectStore,
    InsecureTestCredentialCipher,
    ManagedCredentialResolver,
    ManagedKeyConfig,
    OrganizationCredentialResolver,
    RoutingUsageRecorder,
    SubscriptionOAuthClient,
)
from agent_host.execution.oauth_connections import (
    AnthropicClaudeCodeOAuthConnection,
    OpenAIOAuthConnection,
)
from app.auth import SupabaseJwtVerifier
from app.invitation_emails import build_organization_invitation_email_sender
from app.settings import Settings
from app.task_oidc import BillingTaskOidcVerifier


@dataclass(slots=True)
class ApiDependencies:
    engine: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]
    object_store: InMemoryObjectStore | FileSystemObjectStore | GcsObjectStore
    supabase_jwt_verifier: SupabaseJwtVerifier | None
    organization_service: OrganizationService
    organization_credential_service: OrganizationCredentialService
    organization_credential_oauth_service: OrganizationCredentialOAuthService
    model_router_service: ModelRouterService
    routing_activity_service: RoutingActivityService
    routing_conversation_service: RoutingConversationService
    routing_conversation_title_service: RoutingConversationTitleService | None
    routing_request_log_service: RoutingRequestLogService | None
    routing_billing_service: RoutingBillingService
    routing_billing_admission_service: RoutingBillingAdmissionService
    routing_billing_task_coordinator: RoutingBillingTaskCoordinator
    billing_task_oidc_verifier: BillingTaskOidcVerifier | None
    cloud_tasks: CloudTasksGateway | None
    eval_service: EvalService
    cost_event_service: CostEventService
    routing_usage_recorder: RoutingUsageRecorder
    admin_service: AdminService
    billing_service: BillingService


async def build_api_dependencies(settings: Settings) -> ApiDependencies:
    engine = build_engine(settings)
    session_factory = build_async_session_factory(engine)
    object_store = build_object_store(settings)
    credential_cipher = build_credential_cipher(settings)
    subscription_oauth_client = SubscriptionOAuthClient(
        (OpenAIOAuthConnection(), AnthropicClaudeCodeOAuthConnection())
    )
    organization_credential_service = OrganizationCredentialService(
        cipher=credential_cipher
    )
    organization_credential_resolver = OrganizationCredentialResolver(
        session_factory,
        cipher=credential_cipher,
        oauth_client=subscription_oauth_client,
    )
    managed_credential_resolver = ManagedCredentialResolver(
        organization_credential_resolver,
        ManagedKeyConfig(
            fireworks_api_key=settings.fireworks_api_key,
            openai_api_key=settings.openai_api_key,
            anthropic_api_key=settings.anthropic_api_key,
            meta_ai_api_key=settings.meta_ai_api_key,
        ),
    )
    cost_event_service = CostEventService()
    billing_service = build_billing_service(settings)
    routing_billing = RoutingBillingService(
        deployment_policy=settings.billing_policy_version,
    )
    task_config = settings.billing_tasks_runtime_config
    task_oidc_verifier = (
        BillingTaskOidcVerifier(
            public_api_base_url=task_config.public_api_base_url,
            expected_service_account_email=task_config.oidc_service_account_email,
        )
        if task_config is not None
        else None
    )
    # A legacy deployment stamps every request legacy, so finalization never
    # produces a billable event and never needs the delivery handoff.
    cloud_tasks: CloudTasksGateway | None = None
    delivery_queue: CloudTaskQueue | None = None
    if settings.billing_policy_version != "legacy":
        if task_config is None:
            raise RuntimeError(
                "Validated non-legacy billing settings produced an incomplete runtime."
            )
        cloud_tasks = CloudTasksGateway()
        delivery_queue = CloudTaskQueue(
            project_id=task_config.project_id,
            location=task_config.location,
            queue_id=task_config.delivery_queue,
        )
    task_coordinator = RoutingBillingTaskCoordinator(
        billing=routing_billing,
        cloud_tasks=cloud_tasks,
        delivery_queue=delivery_queue,
    )
    organization_service = OrganizationService(
        invitation_email_sender=build_organization_invitation_email_sender(settings),
    )

    return ApiDependencies(
        engine=engine,
        session_factory=session_factory,
        object_store=object_store,
        supabase_jwt_verifier=(
            SupabaseJwtVerifier(settings) if settings.supabase_configured else None
        ),
        organization_service=organization_service,
        organization_credential_service=organization_credential_service,
        organization_credential_oauth_service=OrganizationCredentialOAuthService(
            cipher=credential_cipher,
            credential_service=organization_credential_service,
            oauth_client=subscription_oauth_client,
        ),
        model_router_service=ModelRouterService(
            cipher=credential_cipher,
            organization_service=organization_service,
            managed_key_resolver=managed_credential_resolver,
            organization_credential_resolver=organization_credential_resolver,
            object_store=object_store,
        ),
        routing_activity_service=RoutingActivityService(),
        routing_conversation_service=RoutingConversationService(
            object_store=object_store,
        ),
        routing_conversation_title_service=(
            RoutingConversationTitleService() if settings.routing_log_bucket else None
        ),
        routing_request_log_service=(
            RoutingRequestLogService(
                object_store=object_store,
                bucket=settings.routing_log_bucket,
            )
            if settings.routing_log_bucket
            else None
        ),
        routing_billing_service=routing_billing,
        # Balance repair after a denial arrives with Metronome provisioning;
        # until then a denied request is simply denied.
        routing_billing_admission_service=RoutingBillingAdmissionService(
            session_factory=session_factory,
            billing=routing_billing,
            metronome_provisioner=None,
        ),
        routing_billing_task_coordinator=task_coordinator,
        billing_task_oidc_verifier=task_oidc_verifier,
        cloud_tasks=cloud_tasks,
        eval_service=EvalService(),
        cost_event_service=cost_event_service,
        routing_usage_recorder=RoutingUsageRecorder(
            CostEventRepository(session_factory)
        ),
        admin_service=AdminService(),
        billing_service=billing_service,
    )


async def close_api_dependencies(dependencies: ApiDependencies) -> None:
    """Release every owned client, disposing the engine even if a close fails."""
    try:
        if dependencies.cloud_tasks is not None:
            await dependencies.cloud_tasks.close()
    finally:
        await dependencies.engine.dispose()


def apply_app_state(
    app: FastAPI,
    *,
    settings: Settings,
    dependencies: ApiDependencies,
) -> None:
    app.state.settings = settings
    app.state.db_engine = dependencies.engine
    app.state.db_session_factory = dependencies.session_factory
    app.state.object_store = dependencies.object_store
    app.state.supabase_jwt_verifier = dependencies.supabase_jwt_verifier
    app.state.organization_service = dependencies.organization_service
    app.state.organization_credential_service = (
        dependencies.organization_credential_service
    )
    app.state.organization_credential_oauth_service = (
        dependencies.organization_credential_oauth_service
    )
    app.state.model_router_service = dependencies.model_router_service
    app.state.routing_activity_service = dependencies.routing_activity_service
    app.state.routing_conversation_service = dependencies.routing_conversation_service
    app.state.routing_conversation_title_service = (
        dependencies.routing_conversation_title_service
    )
    app.state.routing_request_log_service = dependencies.routing_request_log_service
    app.state.routing_billing_service = dependencies.routing_billing_service
    app.state.routing_billing_admission_service = (
        dependencies.routing_billing_admission_service
    )
    app.state.routing_billing_task_coordinator = (
        dependencies.routing_billing_task_coordinator
    )
    app.state.billing_task_oidc_verifier = dependencies.billing_task_oidc_verifier
    app.state.eval_service = dependencies.eval_service
    app.state.cost_event_service = dependencies.cost_event_service
    app.state.routing_usage_recorder = dependencies.routing_usage_recorder
    app.state.admin_service = dependencies.admin_service
    app.state.billing_service = dependencies.billing_service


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


def build_object_store(
    settings: Settings,
) -> InMemoryObjectStore | FileSystemObjectStore | GcsObjectStore:
    if settings.object_store_backend == "memory":
        return InMemoryObjectStore()
    if settings.object_store_backend == "filesystem":
        return FileSystemObjectStore(root=settings.object_store_filesystem_root)
    return GcsObjectStore(client=storage.Client())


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
