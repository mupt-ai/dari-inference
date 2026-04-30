"""Temporal session worker entrypoint."""

from __future__ import annotations

import logging

from temporalio.worker import Worker

from agent_host.execution import (
    connect_temporal_client,
)
from agent_host.observability import (
    init_posthog,
    init_sentry,
    shutdown_posthog,
    start_sentry_heartbeat,
)

from app.bootstrap import build_worker_dependencies
from app.health import start_health_server
from app.sentry_interceptor import SentryWorkerInterceptor
from app.settings import Settings, get_settings
from app.workflow import SessionWorkflow

logger = logging.getLogger(__name__)


async def main(settings: Settings | None = None) -> None:
    """Connect to Temporal and start polling for session workflows."""
    resolved_settings = settings or get_settings()
    init_sentry(
        dsn=resolved_settings.sentry_dsn,
        environment=resolved_settings.dari_env,
        release=resolved_settings.sentry_release,
        service="worker",
        traces_sample_rate=resolved_settings.sentry_traces_sample_rate,
    )
    logging.basicConfig(level=resolved_settings.log_level)
    start_health_server(resolved_settings.health_port)
    init_posthog(
        api_key=resolved_settings.posthog_api_key,
        host=resolved_settings.posthog_host,
    )

    logger.info(
        "session_worker.startup",
        extra={
            "temporal_address": resolved_settings.temporal_address,
            "temporal_namespace": resolved_settings.temporal_namespace,
            "temporal_task_queue": resolved_settings.temporal_task_queue,
            "session_sandbox_backend": resolved_settings.session_sandbox_backend,
            "credentials_cipher_backend": (
                resolved_settings.credentials_cipher_backend
            ),
            "source_snapshot_store_backend": (
                resolved_settings.source_snapshot_store_backend
            ),
            "pi_kernel_temporal_task_queue": (
                resolved_settings.pi_kernel_temporal_task_queue
            ),
            "session_idle_timeout_seconds": (
                resolved_settings.session_idle_timeout_seconds
            ),
        },
    )

    dependencies = build_worker_dependencies(resolved_settings)
    client = await connect_temporal_client(
        address=resolved_settings.temporal_address,
        namespace=resolved_settings.temporal_namespace,
        api_key=resolved_settings.temporal_api_key,
    )
    worker = Worker(
        client,
        task_queue=resolved_settings.temporal_task_queue,
        activities=[
            dependencies.activities.claim_next_queued_message,
            dependencies.activities.prepare_session_execution,
            dependencies.activities.provision_session_sandbox,
            dependencies.activities.pi_loop_initialize,
            dependencies.activities.pi_loop_step,
            dependencies.activities.pi_steppable_advance,
            dependencies.activities.run_provider_call,
            dependencies.activities.persist_pi_kernel_progress,
            dependencies.activities.record_provider_cost,
            dependencies.activities.run_tool_call,
            dependencies.activities.suspend_session_sandbox_if_present,
            dependencies.activities.complete_processed_message,
        ],
        workflows=[SessionWorkflow],
        interceptors=[SentryWorkerInterceptor()],
        max_concurrent_activities=resolved_settings.max_concurrent_activities,
        max_concurrent_workflow_tasks=(resolved_settings.max_concurrent_workflow_tasks),
    )
    heartbeat_task = (
        start_sentry_heartbeat(
            monitor_slug=f"session-worker-{resolved_settings.dari_env}",
        )
        if resolved_settings.sentry_dsn
        else None
    )
    try:
        await worker.run()
    finally:
        if heartbeat_task is not None:
            heartbeat_task.cancel()
        shutdown_posthog()
        await dependencies.engine.dispose()
