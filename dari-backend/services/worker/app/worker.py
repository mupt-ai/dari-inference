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
from app.observability.temporal_interceptors import SentryWorkerInterceptor
from app.settings import Settings
from app.workflow import SessionWorkflow, StarterAgentPublishWorkflow

logger = logging.getLogger(__name__)


async def main(settings: Settings) -> None:
    """Connect to Temporal and start polling for session workflows."""
    init_sentry(
        dsn=settings.sentry_dsn,
        environment=settings.dari_env,
        release=settings.sentry_release,
        service="worker",
        traces_sample_rate=settings.sentry_traces_sample_rate,
    )
    logging.basicConfig(level=settings.log_level)
    start_health_server(settings.health_port)
    init_posthog(
        api_key=settings.posthog_api_key,
        host=settings.posthog_host,
    )

    logger.info(
        "session_worker.startup",
        extra={
            "temporal_address": settings.temporal_address,
            "temporal_namespace": settings.temporal_namespace,
            "temporal_task_queue": settings.temporal_task_queue,
            "session_sandbox_backend": settings.session_sandbox_backend,
            "credentials_cipher_backend": settings.credentials_cipher_backend,
            "source_snapshot_store_backend": settings.source_snapshot_store_backend,
            "session_idle_timeout_seconds": settings.session_idle_timeout_seconds,
        },
    )

    client = await connect_temporal_client(
        address=settings.temporal_address,
        namespace=settings.temporal_namespace,
        api_key=settings.temporal_api_key,
    )
    dependencies = build_worker_dependencies(settings, temporal_client=client)
    worker = Worker(
        client,
        task_queue=settings.temporal_task_queue,
        activities=[
            dependencies.activities.claim_next_queued_message,
            dependencies.activities.prepare_session_execution,
            dependencies.activities.provision_session_sandbox,
            dependencies.activities.runtime_advance,
            dependencies.activities.run_provider_call,
            dependencies.activities.persist_runtime_progress,
            dependencies.activities.persist_runtime_events,
            dependencies.activities.persist_external_tool_request,
            dependencies.activities.deliver_tool_call_webhook,
            dependencies.activities.record_webhook_delivery_failed,
            dependencies.activities.record_provider_cost,
            dependencies.activities.run_tool_call,
            dependencies.activities.suspend_session_sandbox_if_present,
            dependencies.activities.complete_processed_message,
            dependencies.activities.publish_starter_agent,
            dependencies.activities.mark_starter_agent_publish_failed,
        ],
        workflows=[SessionWorkflow, StarterAgentPublishWorkflow],
        interceptors=[SentryWorkerInterceptor()],
        max_concurrent_activities=settings.max_concurrent_activities,
        max_concurrent_workflow_tasks=settings.max_concurrent_workflow_tasks,
    )
    heartbeat_task = (
        start_sentry_heartbeat(
            monitor_slug=f"session-worker-{settings.dari_env}",
        )
        if settings.sentry_dsn
        else None
    )
    try:
        await worker.run()
    finally:
        if heartbeat_task is not None:
            heartbeat_task.cancel()
        shutdown_posthog()
        await dependencies.engine.dispose()
