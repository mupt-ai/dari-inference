"""Temporal worker entrypoint."""

from __future__ import annotations

import logging
from pathlib import Path
from datetime import timedelta

from temporalio.worker import Worker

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
    PiOpenAIResponsesExecutor,
    PiSessionRunner,
    SessionSandboxBackendRegistry,
    SessionSandboxManager,
    SessionRuntimeEnvironmentResolver,
    connect_temporal_client,
)
from app.activities import SessionWorkflowActivities
from app.health import start_health_server
from app.settings import Settings, get_settings
from app.workflow import SessionWorkflow

logger = logging.getLogger(__name__)


async def main(settings: Settings | None = None) -> None:
    """Connect to Temporal and start polling for session workflows."""
    resolved_settings = settings or get_settings()
    logging.basicConfig(level=resolved_settings.log_level)
    start_health_server(resolved_settings.health_port)

    logger.info(
        "worker.startup",
        extra={
            "temporal_address": resolved_settings.temporal_address,
            "temporal_namespace": resolved_settings.temporal_namespace,
            "temporal_task_queue": resolved_settings.temporal_task_queue,
            "session_idle_timeout_seconds": (
                resolved_settings.session_idle_timeout_seconds
            ),
        },
    )

    engine = build_async_engine()
    session_factory = build_async_session_factory(engine)
    credential_cipher = _build_credential_cipher(resolved_settings)
    runtime_environment_resolver = SessionRuntimeEnvironmentResolver(
        session_factory,
        cipher=credential_cipher,
    )
    object_store = _build_object_store(resolved_settings)
    execution_service = SessionExecutionService(
        session_factory,
        message_service=MessageService(),
        object_store=object_store,
        runtime_state_bucket=resolved_settings.source_snapshot_bucket,
    )
    backend_resolver = ExecutionBackendResolver(
        session_factory,
        cipher=credential_cipher,
    )
    session_sandbox_manager = SessionSandboxManager(
        session_factory,
        object_store=object_store,
        source_snapshot_bucket=resolved_settings.source_snapshot_bucket,
        backend_resolver=backend_resolver,
        backend_registry=SessionSandboxBackendRegistry(
            {
                ExecutionBackendProvider.E2B: (
                    LocalSessionSandboxBackend()
                    if resolved_settings.app_env == "test"
                    else E2BSessionSandboxBackend(
                        fallback_template=resolved_settings.e2b_template
                    )
                )
            }
        ),
        sandbox_timeout_seconds=resolved_settings.sandbox_timeout_seconds,
    )
    assert resolved_settings.pi_runtime_root is not None
    pi_session_runner = PiSessionRunner(
        runtime_root=Path(resolved_settings.pi_runtime_root),
        node_executable=resolved_settings.node_executable,
        session_sandbox_manager=session_sandbox_manager,
        runtime_environment_resolver=runtime_environment_resolver,
        sandbox_timeout_seconds=resolved_settings.sandbox_timeout_seconds,
        runner_timeout_seconds=resolved_settings.pi_runner_timeout_seconds,
    )
    pi_openai_responses_executor = PiOpenAIResponsesExecutor(
        runtime_environment_resolver=runtime_environment_resolver,
        timeout_seconds=resolved_settings.pi_runner_timeout_seconds,
    )
    activities = SessionWorkflowActivities(
        execution_service=execution_service,
        pi_openai_responses_executor=pi_openai_responses_executor,
        pi_session_runner=pi_session_runner,
    )
    client = await connect_temporal_client(
        address=resolved_settings.temporal_address,
        namespace=resolved_settings.temporal_namespace,
        api_key=resolved_settings.temporal_api_key,
    )
    worker = Worker(
        client,
        task_queue=resolved_settings.temporal_task_queue,
        activities=[
            activities.claim_next_queued_message,
            activities.prepare_session_execution,
            activities.initialize_pi_session_execution,
            activities.run_pi_step,
            activities.run_pi_llm_call,
            activities.run_pi_tool_call,
            activities.close_pi_session_execution,
            activities.complete_processed_message,
        ],
        workflows=[SessionWorkflow],
    )
    try:
        await worker.run()
    finally:
        await engine.dispose()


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


def _build_object_store(settings: Settings):
    if settings.source_snapshot_store_backend == "memory":
        return InMemoryObjectStore()
    from google.cloud import storage

    return GcsObjectStore(
        client=storage.Client(),
        upload_url_ttl=timedelta(minutes=15),
    )
