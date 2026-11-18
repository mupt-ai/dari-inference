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
    RoutingInternalClient,
    RoutingProviderKeyChecker,
    RoutingActivityService,
    RoutingConversationService,
    RoutingConversationTitleService,
    RoutingRequestLogService,
    StripeSdkCheckoutClient,
    UserErasureService,
)
from agent_host.application.link import RoutingLinkApps
from agent_host.db import build_async_engine, build_async_session_factory, metadata
from agent_host.execution import (
    ClaudeSubscriptionRecovery,
    CodexSubscriptionRecovery,
    SubscriptionResets,
    SubscriptionUsageReader,
    CostEventRepository,
    GcsObjectStore,
    GoogleKmsCredentialCipher,
    FileSystemObjectStore,
    InMemoryObjectStore,
    InsecureTestCredentialCipher,
    HttpClaudeResetClient,
    HttpCodexUsageClient,
    ManagedKeyConfig,
    OrganizationCredentialResolver,
    RoutingUsageRecorder,
    SubscriptionOAuthClient,
)
from agent_host.execution.oauth_connections import (
    AnthropicClaudeCodeOAuthConnection,
    MetaMuseOAuthConnection,
    OpenAIOAuthConnection,
    OpenCodeGoConnection,
)
from app.auth import SupabaseJwtVerifier
from app.invitation_emails import build_organization_invitation_email_sender
from app.settings import Settings


@dataclass(slots=True)
class ApiDependencies:
    engine: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]
    object_store: InMemoryObjectStore | FileSystemObjectStore | GcsObjectStore
    supabase_jwt_verifier: SupabaseJwtVerifier | None
    organization_service: OrganizationService
    organization_credential_service: OrganizationCredentialService
    organization_credential_oauth_service: OrganizationCredentialOAuthService
    link_apps: RoutingLinkApps
    claude_subscription_recovery: ClaudeSubscriptionRecovery
    codex_subscription_recovery: CodexSubscriptionRecovery
    subscription_usage_reader: SubscriptionUsageReader
    subscription_resets: SubscriptionResets
    model_router_service: ModelRouterService
    routing_activity_service: RoutingActivityService
    routing_conversation_service: RoutingConversationService
    routing_conversation_title_service: RoutingConversationTitleService | None
    routing_request_log_service: RoutingRequestLogService | None
    eval_service: EvalService
    cost_event_service: CostEventService
    routing_usage_recorder: RoutingUsageRecorder
    admin_service: AdminService
    user_erasure_service: UserErasureService
    billing_service: BillingService


async def build_api_dependencies(settings: Settings) -> ApiDependencies:
    engine = build_engine(settings)
    session_factory = build_async_session_factory(engine)
    object_store = build_object_store(settings)
    credential_cipher = build_credential_cipher(settings)
    subscription_oauth_client = SubscriptionOAuthClient(
        (
            OpenAIOAuthConnection(),
            AnthropicClaudeCodeOAuthConnection(),
            MetaMuseOAuthConnection(),
            OpenCodeGoConnection(),
        )
    )
    routing = RoutingInternalClient(
        routing_url=settings.routing_url,
        internal_token=settings.routing_internal_token,
    )
    organization_credential_service = OrganizationCredentialService(
        cipher=credential_cipher,
        key_checker=RoutingProviderKeyChecker(routing),
    )
    organization_credential_resolver = OrganizationCredentialResolver(
        cipher=credential_cipher,
        oauth_client=subscription_oauth_client,
    )
    managed_keys = ManagedKeyConfig(
        fireworks_api_key=settings.fireworks_api_key,
        openai_api_key=settings.openai_api_key,
        anthropic_api_key=settings.anthropic_api_key,
        meta_ai_api_key=settings.meta_ai_api_key,
        xai_api_key=settings.xai_api_key,
    )
    cost_event_service = CostEventService()
    billing_service = build_billing_service(settings)
    organization_service = OrganizationService(
        invitation_email_sender=build_organization_invitation_email_sender(settings),
    )

    codex_client = HttpCodexUsageClient(settings.codex_backend_url)
    claude_client = HttpClaudeResetClient()
    return ApiDependencies(
        engine=engine,
        session_factory=session_factory,
        object_store=object_store,
        supabase_jwt_verifier=(
            SupabaseJwtVerifier(settings) if settings.supabase_configured else None
        ),
        organization_service=organization_service,
        organization_credential_service=organization_credential_service,
        link_apps=RoutingLinkApps(routing),
        organization_credential_oauth_service=OrganizationCredentialOAuthService(
            cipher=credential_cipher,
            credential_service=organization_credential_service,
            oauth_client=subscription_oauth_client,
        ),
        claude_subscription_recovery=ClaudeSubscriptionRecovery(
            resolver=organization_credential_resolver,
            reset_client=claude_client,
        ),
        codex_subscription_recovery=CodexSubscriptionRecovery(
            resolver=organization_credential_resolver,
            usage_client=codex_client,
        ),
        subscription_usage_reader=SubscriptionUsageReader(
            resolver=organization_credential_resolver,
            credential_service=organization_credential_service,
            codex_usage_reader=codex_client.subscription_usage,
            claude_usage_reader=lambda token, _account_id: claude_client.subscription_usage(token),
        ),
        subscription_resets=SubscriptionResets(
            resolver=organization_credential_resolver,
            credential_service=organization_credential_service,
            codex_client=codex_client,
            claude_client=claude_client,
        ),
        model_router_service=ModelRouterService(
            cipher=credential_cipher,
            organization_service=organization_service,
            managed_key_resolver=managed_keys,
            organization_credential_resolver=organization_credential_resolver,
            object_store=object_store,
            codex_backend_url=settings.codex_backend_url,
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
        eval_service=EvalService(),
        cost_event_service=cost_event_service,
        routing_usage_recorder=RoutingUsageRecorder(
            CostEventRepository(session_factory)
        ),
        admin_service=AdminService(),
        user_erasure_service=UserErasureService(object_store=object_store),
        billing_service=billing_service,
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
    app.state.object_store = dependencies.object_store
    app.state.supabase_jwt_verifier = dependencies.supabase_jwt_verifier
    app.state.organization_service = dependencies.organization_service
    app.state.organization_credential_service = (
        dependencies.organization_credential_service
    )
    app.state.link_apps = dependencies.link_apps
    app.state.organization_credential_oauth_service = (
        dependencies.organization_credential_oauth_service
    )
    app.state.claude_subscription_recovery = dependencies.claude_subscription_recovery
    app.state.codex_subscription_recovery = dependencies.codex_subscription_recovery
    app.state.subscription_usage_reader = dependencies.subscription_usage_reader
    app.state.subscription_resets = dependencies.subscription_resets
    app.state.model_router_service = dependencies.model_router_service
    app.state.routing_activity_service = dependencies.routing_activity_service
    app.state.routing_conversation_service = dependencies.routing_conversation_service
    app.state.routing_conversation_title_service = (
        dependencies.routing_conversation_title_service
    )
    app.state.routing_request_log_service = dependencies.routing_request_log_service
    app.state.eval_service = dependencies.eval_service
    app.state.cost_event_service = dependencies.cost_event_service
    app.state.routing_usage_recorder = dependencies.routing_usage_recorder
    app.state.admin_service = dependencies.admin_service
    app.state.user_erasure_service = dependencies.user_erasure_service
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
        complimentary_coupon_id=settings.stripe_complimentary_coupon_id,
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
