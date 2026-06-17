"""Dependency construction helpers for the session worker."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from google.cloud import kms, storage
from sqlalchemy.ext.asyncio import AsyncEngine
from temporalio.client import Client

from agent_host.application import (
    AgentPublishingService,
    AgentWebhookService,
    CostEventService,
    MessageService,
    SessionExecutionService,
    SourceSnapshotService,
    UrlLibWebhookHttpDispatcher,
)
from agent_host.db import build_async_engine, build_async_session_factory
from agent_host.domain import ExecutionBackendProvider
from agent_host.execution import (
    CostEventRepository,
    DatabaseCostTracker,
    DEFAULT_E2B_PRICING,
    DEFAULT_MODAL_PRICING,
    E2BPreparedRuntimeBuilder,
    E2BSessionSandboxBackend,
    FileSystemObjectStore,
    GcsObjectStore,
    GoogleKmsCredentialCipher,
    InMemoryPreparedRuntimeBuilder,
    InMemoryObjectStore,
    InsecureTestCredentialCipher,
    LocalSessionSandboxBackend,
    ManagedCredentialResolver,
    ManagedKeyConfig,
    ModalPreparedRuntimeBuilder,
    ModalSessionSandboxBackend,
    OrganizationCredentialResolver,
    ObjectStorePiWorkflowSnapshotStore,
    LlmProviderExecutor,
    PiRuntimeAdapter,
    PiRuntimeRpcExecutor,
    SandboxToolExecutor,
    PreparedRuntimeBuilder,
    PreparedRuntimeBuilderRegistry,
    CustomRuntimeServerAdapter,
    RuntimeAdapterRegistry,
    SessionSandboxBackendRegistry,
    SessionSandboxManager,
    SessionRuntimeEnvironmentResolver,
)
from app.activities.session import SessionWorkflowActivities
from app.settings import Settings
from app.workflow.activities.timeouts import TOOL_ACTIVITY_TIMEOUT


@dataclass(slots=True)
class WorkerDependencies:
    engine: AsyncEngine
    activities: SessionWorkflowActivities


def build_worker_dependencies(
    settings: Settings,
    *,
    temporal_client: Client | None = None,
) -> WorkerDependencies:
    engine = build_async_engine()
    session_factory = build_async_session_factory(engine)
    credential_cipher = build_credential_cipher(settings)
    organization_credential_resolver = OrganizationCredentialResolver(
        session_factory,
        cipher=credential_cipher,
    )
    managed_keys = ManagedKeyConfig(
        baseten_api_key=settings.baseten_api_key,
        openai_api_key=settings.openai_api_key,
        anthropic_api_key=settings.anthropic_api_key,
        e2b_api_key=settings.e2b_api_key,
        modal_token=settings.modal_token,
    )
    managed_credential_resolver = ManagedCredentialResolver(
        organization_credential_resolver,
        managed_keys,
    )
    runtime_environment_resolver = SessionRuntimeEnvironmentResolver(
        session_factory,
        credential_resolver=managed_credential_resolver,
        credential_cipher=credential_cipher,
        routing_internal_token=settings.routing_internal_token,
    )
    object_store = build_object_store(settings)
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
        CostEventService(),
        lifecycle_webhook_service=agent_webhook_service,
    )
    execution_service = SessionExecutionService(
        session_factory,
        message_service=message_service,
        object_store=object_store,
        routing_base_url=settings.routing_base_url,
    )
    cost_tracker = DatabaseCostTracker(
        CostEventRepository(session_factory),
        e2b_pricing=DEFAULT_E2B_PRICING,
        modal_pricing=DEFAULT_MODAL_PRICING,
    )
    prepared_runtime_builder = build_prepared_runtime_builder(settings)
    source_snapshot_service = SourceSnapshotService(
        bucket=settings.source_snapshot_bucket,
        object_store=object_store,
        max_archive_size_bytes=settings.source_snapshot_max_size_bytes,
    )
    agent_publishing_service = AgentPublishingService(
        object_store=object_store,
        organization_credential_resolver=managed_credential_resolver,
        prepared_runtime_builder=prepared_runtime_builder,
        max_source_snapshot_archive_size_bytes=settings.source_snapshot_max_size_bytes,
    )
    session_sandbox_manager = SessionSandboxManager(
        session_factory,
        object_store=object_store,
        source_snapshot_bucket=settings.source_snapshot_bucket,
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
        cost_tracker=cost_tracker,
    )
    pi_snapshot_store = ObjectStorePiWorkflowSnapshotStore(
        object_store=object_store,
        bucket=settings.source_snapshot_bucket or "pi-workflow-snapshots",
    )
    sandbox_tool_executor = SandboxToolExecutor(
        session_sandbox_manager=session_sandbox_manager,
        runtime_environment_resolver=runtime_environment_resolver,
        command_timeout_seconds=int(TOOL_ACTIVITY_TIMEOUT.total_seconds()),
        snapshot_store=pi_snapshot_store,
    )
    pi_runtime_rpc_executor = PiRuntimeRpcExecutor(
        session_sandbox_manager=session_sandbox_manager,
        runtime_environment_resolver=runtime_environment_resolver,
        snapshot_store=pi_snapshot_store,
        timeout_seconds=settings.pi_runner_timeout_seconds,
        pi_ai_import=settings.pi_ai_import,
    )
    llm_provider_executor = LlmProviderExecutor(
        runner_path=settings.llm_provider_runner_path,
        timeout_seconds=settings.pi_runner_timeout_seconds,
        runtime_environment_resolver=runtime_environment_resolver,
        object_store_bucket=settings.source_snapshot_bucket,
        object_store_filesystem_root=settings.source_snapshot_filesystem_root,
        pi_ai_import=settings.pi_ai_import,
        snapshot_store=pi_snapshot_store,
        routing_base_url=settings.routing_base_url,
    )
    runtime_adapter_registry = RuntimeAdapterRegistry(
        {
            "pi": PiRuntimeAdapter(pi_runtime_rpc_executor),
            "customRuntimeServer": CustomRuntimeServerAdapter(
                session_sandbox_manager=session_sandbox_manager,
                runtime_environment_resolver=runtime_environment_resolver,
                timeout_seconds=settings.pi_runner_timeout_seconds,
            ),
        }
    )
    return WorkerDependencies(
        engine=engine,
        activities=SessionWorkflowActivities(
            session_factory=session_factory,
            execution_service=execution_service,
            agent_webhook_service=agent_webhook_service,
            source_snapshot_service=source_snapshot_service,
            agent_publishing_service=agent_publishing_service,
            cost_tracker=cost_tracker,
            sandbox_tool_executor=sandbox_tool_executor,
            runtime_adapter_registry=runtime_adapter_registry,
            llm_provider_executor=llm_provider_executor,
            session_sandbox_manager=session_sandbox_manager,
            temporal_client=temporal_client,
        ),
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


def build_object_store(
    settings: Settings,
) -> InMemoryObjectStore | FileSystemObjectStore | GcsObjectStore:
    if settings.source_snapshot_store_backend == "memory":
        return InMemoryObjectStore()
    if settings.source_snapshot_store_backend == "filesystem":
        return FileSystemObjectStore(root=settings.source_snapshot_filesystem_root)
    return GcsObjectStore(
        client=storage.Client(),
        upload_url_ttl=timedelta(minutes=15),
    )
