"""Temporal worker entrypoint."""

from __future__ import annotations

import logging

from temporalio.worker import Worker

from agent_host.execution import connect_temporal_client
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

    client = await connect_temporal_client(
        address=resolved_settings.temporal_address,
        namespace=resolved_settings.temporal_namespace,
        api_key=resolved_settings.temporal_api_key,
    )
    worker = Worker(
        client,
        task_queue=resolved_settings.temporal_task_queue,
        workflows=[SessionWorkflow],
    )
    await worker.run()
