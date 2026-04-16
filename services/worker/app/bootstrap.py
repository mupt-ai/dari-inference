"""Dependency construction helpers for the session worker."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from google.cloud import kms, storage
from sqlalchemy.ext.asyncio import AsyncEngine

from agent_host.application import MessageService, SessionExecutionService
from agent_host.db import build_async_engine, build_async_session_factory
from agent_host.domain import ExecutionBackendProvider
from agent_host.execution import (
    E2BSessionSandboxBackend,
    ExecutionBackendResolver,
    GcsObjectStore,
    GoogleKmsCredentialCipher,
    InMemoryObjectStore,
    InsecureTestCredentialCipher,
    LocalSessionSandboxBackend,
    OrganizationCredentialResolver,
    PiOpenAIResponsesExecutor,
    PiToolSandboxExecutor,
    SessionSandboxBackendRegistry,
    SessionSandboxManager,
    SessionRuntimeEnvironmentResolver,
)
from app.activities import SessionWorkflowActivities
from app.settings import Settings


@dataclass(slots=True)
class WorkerDependencies:
    """Resolved worker dependencies used by the Temporal worker process."""

    engine: AsyncEngine
    activities: SessionWorkflowActivities


def build_worker_dependencies(settings: Settings) -> WorkerDependencies:
    """Construct the long-lived session worker dependencies."""
    engine = build_async_engine()
    session_factory = build_async_session_factory(engine)
    credential_cipher = build_credential_cipher(settings)
    organization_credential_resolver = OrganizationCredentialResolver(
        session_factory,
        cipher=credential_cipher,
    )
    runtime_environment_resolver = SessionRuntimeEnvironmentResolver(
        session_factory,
        credential_resolver=organization_credential_resolver,
    )
    object_store = build_object_store(settings)
    execution_service = SessionExecutionService(
        session_factory,
        message_service=MessageService(),
        object_store=object_store,
    )
    backend_resolver = ExecutionBackendResolver(
        session_factory,
        cipher=credential_cipher,
        credential_resolver=organization_credential_resolver,
    )
    session_sandbox_manager = SessionSandboxManager(
        session_factory,
        object_store=object_store,
        source_snapshot_bucket=settings.source_snapshot_bucket,
        backend_resolver=backend_resolver,
        credential_resolver=organization_credential_resolver,
        backend_registry=SessionSandboxBackendRegistry(
            {
                ExecutionBackendProvider.E2B: (
                    LocalSessionSandboxBackend()
                    if settings.session_sandbox_backend == "local"
                    else E2BSessionSandboxBackend(fallback_template=settings.e2b_template)
                )
            }
        ),
        sandbox_timeout_seconds=settings.sandbox_timeout_seconds,
    )
    pi_openai_responses_executor = PiOpenAIResponsesExecutor(
        object_store=object_store,
        runtime_environment_resolver=runtime_environment_resolver,
        timeout_seconds=settings.pi_runner_timeout_seconds,
    )
    pi_tool_sandbox_executor = PiToolSandboxExecutor(
        session_sandbox_manager=session_sandbox_manager,
        runtime_environment_resolver=runtime_environment_resolver,
        command_timeout_seconds=settings.sandbox_timeout_seconds,
    )
    return WorkerDependencies(
        engine=engine,
        activities=SessionWorkflowActivities(
            session_factory=session_factory,
            execution_service=execution_service,
            pi_openai_responses_executor=pi_openai_responses_executor,
            pi_tool_sandbox_executor=pi_tool_sandbox_executor,
            session_sandbox_manager=session_sandbox_manager,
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


def build_object_store(settings: Settings) -> InMemoryObjectStore | GcsObjectStore:
    """Construct the object store used for source snapshots."""
    if settings.source_snapshot_store_backend == "memory":
        return InMemoryObjectStore()
    return GcsObjectStore(
        client=storage.Client(),
        upload_url_ttl=timedelta(minutes=15),
    )
