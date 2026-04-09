"""Temporal bootstrap helpers for the API service."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from temporalio.client import Client
from temporalio.exceptions import WorkflowAlreadyStartedError

from agent_host.application import (
    MessageProcessingResult,
    MessageService,
    SESSION_WORKFLOW_NAME,
    SESSION_WORKFLOW_WAKE_SIGNAL,
)
from agent_host.contracts import SessionWorkflowInput, SessionWorkflowWakeSignal
from agent_host.execution import VersionedMessageProcessor, connect_temporal_client
from app.settings import Settings


class TemporalNotConfiguredError(RuntimeError):
    """Raised when a request needs Temporal before infra has been updated."""


class DisabledTemporalClient:
    """Sentinel client used when Temporal runtime config is not available yet."""


class _InMemoryWorkflowHandle:
    """No-op workflow handle used by API tests."""

    def __init__(
        self,
        workflow_id: str,
        signal_handler: Callable[[str, str, object], Awaitable[None]] | None,
    ) -> None:
        self._workflow_id = workflow_id
        self._signal_handler = signal_handler

    async def signal(self, signal_name: str, signal_arg: object) -> None:
        if self._signal_handler is None:
            return
        await self._signal_handler(self._workflow_id, signal_name, signal_arg)


class InMemoryTemporalClient:
    """Minimal in-memory Temporal client for hermetic API tests."""

    def __init__(self) -> None:
        self._workflow_handles: dict[str, _InMemoryWorkflowHandle] = {}
        self._signal_handler: Callable[[str, str, object], Awaitable[None]] | None = (
            None
        )

    def set_signal_handler(
        self,
        signal_handler: Callable[[str, str, object], Awaitable[None]] | None,
    ) -> None:
        """Install a callback invoked when in-memory workflows are signaled."""
        self._signal_handler = signal_handler
        self._workflow_handles = {
            workflow_id: _InMemoryWorkflowHandle(workflow_id, signal_handler)
            for workflow_id in self._workflow_handles
        }

    async def start_workflow(
        self,
        workflow_name: str,
        workflow_input: SessionWorkflowInput,
        *,
        id: str,
        task_queue: str,
    ) -> None:
        del workflow_input, task_queue
        if id in self._workflow_handles:
            raise WorkflowAlreadyStartedError(id, workflow_name)
        self._workflow_handles[id] = _InMemoryWorkflowHandle(id, self._signal_handler)

    def get_workflow_handle(self, workflow_id: str) -> _InMemoryWorkflowHandle:
        return self._workflow_handles.setdefault(
            workflow_id,
            _InMemoryWorkflowHandle(workflow_id, self._signal_handler),
        )


TemporalClientLike = Client | InMemoryTemporalClient | DisabledTemporalClient


async def create_temporal_client(
    settings: Settings,
    *,
    in_memory_signal_handler: Callable[[str, str, object], Awaitable[None]]
    | None = None,
) -> TemporalClientLike:
    """Create a Temporal client for the configured environment."""
    if settings.app_env == "test":
        client = InMemoryTemporalClient()
        client.set_signal_handler(in_memory_signal_handler)
        return client
    if not settings.temporal_configured:
        return DisabledTemporalClient()
    assert settings.temporal_address is not None
    assert settings.temporal_namespace is not None

    return await connect_temporal_client(
        address=settings.temporal_address,
        namespace=settings.temporal_namespace,
        api_key=settings.temporal_api_key,
    )


def require_temporal_client(client: TemporalClientLike) -> None:
    """Fail fast when runtime config has not caught up with the deployed image."""
    if isinstance(client, DisabledTemporalClient):
        msg = "Temporal session execution is not configured."
        raise TemporalNotConfiguredError(msg)


async def start_or_signal_session_workflow(
    client: TemporalClientLike,
    *,
    settings: Settings,
    session_id: str,
    trigger: str = "message_enqueued",
) -> None:
    """Ensure a per-session workflow exists and is woken for new work."""
    require_temporal_client(client)
    workflow_id = session_id
    try:
        await client.start_workflow(
            SESSION_WORKFLOW_NAME,
            SessionWorkflowInput(session_id=session_id),
            id=workflow_id,
            task_queue=settings.temporal_task_queue,
        )
    except WorkflowAlreadyStartedError:
        pass

    handle = client.get_workflow_handle(workflow_id)
    await handle.signal(
        SESSION_WORKFLOW_WAKE_SIGNAL,
        SessionWorkflowWakeSignal(trigger=trigger),
    )


def build_in_memory_session_signal_handler(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    message_service: MessageService,
    processor: VersionedMessageProcessor,
) -> Callable[[str, str, object], Awaitable[None]]:
    """Build the test-only in-memory session workflow signal handler."""

    async def handle_signal(
        session_id: str,
        signal_name: str,
        signal_arg: object,
    ) -> None:
        del signal_arg
        if signal_name != SESSION_WORKFLOW_WAKE_SIGNAL:
            return

        while True:
            async with session_factory() as session:
                message = await message_service.start_next_queued_message(
                    session,
                    session_id=session_id,
                )
            if message is None:
                return

            try:
                result = await processor(message)
            except Exception as exc:  # pragma: no cover - defensive fallback
                result = MessageProcessingResult(
                    status="failed",
                    output={"error": {"message": str(exc)}},
                )

            async with session_factory() as session:
                await message_service.complete_processed_message(
                    session,
                    session_id=session_id,
                    message_id=message.id,
                    result=result,
                )

    return handle_signal
