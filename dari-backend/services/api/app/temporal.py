"""Temporal bootstrap helpers for the API service."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from temporalio.client import Client
from temporalio.exceptions import WorkflowAlreadyStartedError

from agent_host.application import (
    MessageEventSpec,
    MessageProcessingResult,
    MessageService,
    SESSION_WORKFLOW_EXTERNAL_TOOL_RESULT_SIGNAL,
    SESSION_WORKFLOW_NAME,
    SESSION_WORKFLOW_WAKE_SIGNAL,
    STARTER_AGENT_WORKFLOW_NAME,
)
from agent_host.contracts import (
    AgentManifest,
    ExternalToolResultSignal,
    SessionWorkflowInput,
    SessionWorkflowWakeSignal,
    StarterAgentPublishWorkflowInput,
)
from agent_host.db import Session, Version
from agent_host.execution import (
    SessionRuntimeEnvironmentResolver,
    connect_temporal_client,
)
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
        workflow_input: object,
        *,
        id: str,
        task_queue: str,
        run_timeout: timedelta | None = None,
    ) -> None:
        del workflow_input, task_queue, run_timeout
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
    if settings.temporal_client_backend == "in_memory":
        client = InMemoryTemporalClient()
        client.set_signal_handler(in_memory_signal_handler)
        return client
    if settings.temporal_client_backend == "disabled":
        return DisabledTemporalClient()
    if not settings.temporal_configured:
        raise RuntimeError(
            "TEMPORAL_ADDRESS and TEMPORAL_NAMESPACE are not configured."
        )
    if settings.temporal_address is None:
        raise RuntimeError("TEMPORAL_ADDRESS is not configured.")
    if settings.temporal_namespace is None:
        raise RuntimeError("TEMPORAL_NAMESPACE is not configured.")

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


async def signal_external_tool_result(
    client: TemporalClientLike,
    *,
    session_id: str,
    signal: ExternalToolResultSignal,
) -> None:
    """Signal a waiting session workflow with a caller-executed tool result."""
    require_temporal_client(client)
    handle = client.get_workflow_handle(session_id)
    await handle.signal(SESSION_WORKFLOW_EXTERNAL_TOOL_RESULT_SIGNAL, signal)


async def start_starter_agent_workflow(
    client: TemporalClientLike,
    *,
    settings: Settings,
    agent_id: str,
    organization_id: str,
    user_id: str,
) -> None:
    """Start the durable publish workflow for a dashboard starter agent."""
    require_temporal_client(client)
    workflow_id = f"starter-agent-{agent_id}"
    try:
        await client.start_workflow(
            STARTER_AGENT_WORKFLOW_NAME,
            StarterAgentPublishWorkflowInput(
                agent_id=agent_id,
                organization_id=organization_id,
                user_id=user_id,
                activity_task_queue=settings.temporal_task_queue,
            ),
            id=workflow_id,
            task_queue=settings.temporal_task_queue,
            run_timeout=timedelta(minutes=45),
        )
    except WorkflowAlreadyStartedError:
        pass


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
            SessionWorkflowInput(
                session_id=session_id,
                idle_timeout_seconds=settings.session_idle_timeout_seconds,
                continue_as_new_after_messages=(
                    settings.session_workflow_continue_as_new_after_messages
                ),
                activity_task_queue=settings.temporal_task_queue,
            ),
            id=workflow_id,
            task_queue=settings.temporal_task_queue,
            run_timeout=timedelta(
                seconds=settings.session_workflow_run_timeout_seconds
            ),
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
    runtime_environment_resolver: SessionRuntimeEnvironmentResolver,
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
                result = await _process_in_memory_pi_message(
                    session_factory,
                    session_id=session_id,
                    message=message,
                    runtime_environment_resolver=runtime_environment_resolver,
                )
            except (RuntimeError, ValueError) as exc:
                # Domain failures surface as a failed processing result so the
                # test harness sees the same shape prod does. Programming bugs
                # (AssertionError, TypeError, ...) must propagate.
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


async def _process_in_memory_pi_message(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    session_id: str,
    message,
    runtime_environment_resolver: SessionRuntimeEnvironmentResolver,
) -> MessageProcessingResult:
    manifest = await _load_session_manifest(session_factory, session_id)

    try:
        await runtime_environment_resolver.build_sandbox_environment(session_id)
        if manifest.llm is not None:
            await runtime_environment_resolver.resolve_llm_api_key(session_id)
    except Exception as exc:
        return MessageProcessingResult(
            status="failed",
            output={"error": {"message": str(exc)}},
        )

    response_text = f"Pi response: {_first_text_part(message.parts)}"
    return MessageProcessingResult(
        status="completed",
        output={"parts": [{"type": "text", "text": response_text}]},
        events=(
            MessageEventSpec(
                event_type="assistant.message_completed",
                data={"content": [{"type": "text", "text": response_text}]},
            ),
        ),
    )


async def _load_session_manifest(
    session_factory: async_sessionmaker[AsyncSession],
    session_id: str,
) -> AgentManifest:
    async with session_factory() as session:
        session_record = await session.get(Session, session_id)
        if session_record is None:
            raise RuntimeError(f"Unknown session {session_id!r}.")
        version = await session.get(Version, session_record.version_id)
        if version is None:
            raise RuntimeError(
                f"Session {session_id!r} is pinned to a missing version."
            )
    return AgentManifest.from_stored_object(version.manifest_json)


def _first_text_part(parts: list[dict[str, Any]]) -> str:
    for part in parts:
        if part.get("type") == "text":
            text = part.get("text")
            if isinstance(text, str) and text.strip():
                return text
    return "No text provided."
