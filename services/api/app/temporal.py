"""Temporal bootstrap helpers for the API service."""

from __future__ import annotations

from temporalio.client import Client
from temporalio.exceptions import WorkflowAlreadyStartedError

from agent_host.contracts import (
    SESSION_WORKFLOW_NAME,
    SessionWorkflowInput,
    SessionWorkflowWakeSignal,
    build_session_workflow_id,
)
from agent_host.execution import connect_temporal_client
from app.settings import Settings


def is_temporal_configured(settings: Settings) -> bool:
    """Return whether this API instance should connect to Temporal."""
    return bool(settings.temporal_address and settings.temporal_namespace)


async def create_temporal_client(settings: Settings) -> Client:
    """Create a Temporal client for the configured environment."""
    if not is_temporal_configured(settings):
        raise RuntimeError("Temporal is not configured.")

    return await connect_temporal_client(
        address=settings.temporal_address,
        namespace=settings.temporal_namespace,
        api_key=settings.temporal_api_key,
    )


async def start_or_signal_session_workflow(
    client: Client,
    *,
    settings: Settings,
    session_id: str,
    trigger: str = "message_enqueued",
) -> None:
    """Ensure a per-session workflow exists and is woken for new work."""
    workflow_id = build_session_workflow_id(session_id)
    try:
        await client.start_workflow(
            SESSION_WORKFLOW_NAME,
            SessionWorkflowInput(session_id=session_id),
            id=workflow_id,
            task_queue=settings.temporal_task_queue,
        )
    except WorkflowAlreadyStartedError:
        handle = client.get_workflow_handle(workflow_id)
        await handle.signal("wake", SessionWorkflowWakeSignal(trigger=trigger))
