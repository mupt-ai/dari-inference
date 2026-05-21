"""Temporal activities for managed session execution."""

from __future__ import annotations

import asyncio
from contextlib import suppress
import logging
import time

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from temporalio import activity
from temporalio.client import Client
from temporalio.exceptions import ApplicationError

from agent_host.application import (
    AgentPublishingService,
    AgentWebhookService,
    SessionExecutionService,
    SourceSnapshotService,
    mark_hello_pi_starter_agent_publish_failed,
    publish_hello_pi_starter_agent,
)
from agent_host.contracts import (
    ClaimedQueuedMessage,
    MessageResponse,
    PiCompletedToolCall,
    PiTurnPrepared,
    PiProviderCallRequest,
    PiProviderCallResult,
    PiProviderCost,
    PiSteppableAdvanceRequest,
    PiSteppableAdvanceResult,
    PiToolExecutionRequest,
    PiWorkflowSnapshotRef,
    SessionTurnEvent,
    SessionTurnResult,
)
from agent_host.contracts.helpers.datetimes import parse_datetime
from agent_host.db import SessionSandbox
from agent_host.execution import (
    CostTracker,
    PiAiProviderExecutor,
    PiSteppableRpcExecutor,
    PiToolSandboxExecutor,
    SessionSandboxManager,
)
from agent_host.execution.pi.tool_sandbox_executor import (
    ManagedCustomToolExecutionError,
)
from agent_host.observability import capture_async as capture_event
from app.activity_names import (
    CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
    COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME,
    MARK_STARTER_AGENT_PUBLISH_FAILED_ACTIVITY_NAME,
    DELIVER_TOOL_CALL_WEBHOOK_ACTIVITY_NAME,
    PERSIST_EXTERNAL_TOOL_REQUEST_ACTIVITY_NAME,
    PERSIST_PI_EVENTS_ACTIVITY_NAME,
    PERSIST_PI_PROGRESS_ACTIVITY_NAME,
    PI_STEPPABLE_ADVANCE_ACTIVITY_NAME,
    PREPARE_SESSION_EXECUTION_ACTIVITY_NAME,
    PUBLISH_STARTER_AGENT_ACTIVITY_NAME,
    PROVISION_SESSION_SANDBOX_ACTIVITY_NAME,
    RECORD_PROVIDER_COST_ACTIVITY_NAME,
    RECORD_WEBHOOK_DELIVERY_FAILED_ACTIVITY_NAME,
    RUN_PROVIDER_CALL_ACTIVITY_NAME,
    RUN_TOOL_CALL_ACTIVITY_NAME,
    SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME,
)
from app.activities.support import (
    load_cost_attribution,
    load_session_attribution,
)
from app.workflow.activities.timeouts import PROVIDER_ACTIVITY_HEARTBEAT_INTERVAL


logger = logging.getLogger(__name__)


async def _heartbeat_activity_until_cancelled(
    *,
    interval: float,
    details: dict[str, str],
) -> None:
    while True:
        await asyncio.sleep(interval)
        activity.heartbeat(details)


async def _cancel_background_task(task: asyncio.Task[None]) -> None:
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


class SessionWorkflowActivities:
    """DB-backed activity implementations for one session workflow."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        execution_service: SessionExecutionService,
        agent_webhook_service: AgentWebhookService,
        source_snapshot_service: SourceSnapshotService,
        agent_publishing_service: AgentPublishingService,
        cost_tracker: CostTracker,
        pi_tool_sandbox_executor: PiToolSandboxExecutor,
        session_sandbox_manager: SessionSandboxManager,
        pi_steppable_rpc_executor: PiSteppableRpcExecutor | None = None,
        pi_provider_executor: PiAiProviderExecutor | None = None,
        temporal_client: Client | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._execution_service = execution_service
        self._agent_webhook_service = agent_webhook_service
        self._source_snapshot_service = source_snapshot_service
        self._agent_publishing_service = agent_publishing_service
        self._cost_tracker = cost_tracker
        self._pi_tool_sandbox_executor = pi_tool_sandbox_executor
        self._pi_steppable_rpc_executor = pi_steppable_rpc_executor
        self._pi_provider_executor = pi_provider_executor
        self._session_sandbox_manager = session_sandbox_manager
        self._temporal_client = temporal_client
        self._background_tool_tasks: set[asyncio.Task[None]] = set()

    @activity.defn(name=PUBLISH_STARTER_AGENT_ACTIVITY_NAME)
    async def publish_starter_agent(
        self,
        agent_id: str,
        organization_id: str,
        user_id: str,
    ) -> str:
        """Publish the dashboard starter agent's first version."""
        async with self._session_factory() as session:
            published = await publish_hello_pi_starter_agent(
                session,
                agent_id=agent_id,
                organization_id=organization_id,
                user_id=user_id,
                source_snapshot_service=self._source_snapshot_service,
                publishing_service=self._agent_publishing_service,
            )
        if published.active_version_id is None:
            raise RuntimeError("Published starter agent is missing active_version_id.")
        return published.active_version_id

    @activity.defn(name=MARK_STARTER_AGENT_PUBLISH_FAILED_ACTIVITY_NAME)
    async def mark_starter_agent_publish_failed(
        self,
        agent_id: str,
        organization_id: str,
        failure_reason: str,
    ) -> None:
        """Persist the starter agent's terminal publish failure."""
        async with self._session_factory() as session:
            await mark_hello_pi_starter_agent_publish_failed(
                session,
                agent_id=agent_id,
                organization_id=organization_id,
                failure_reason=failure_reason,
            )

    @activity.defn(name=CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME)
    async def claim_next_queued_message(
        self,
        session_id: str,
    ) -> ClaimedQueuedMessage | None:
        """Claim the next queued message in order for one session."""
        return await self._execution_service.claim_next_queued_message(
            session_id=session_id,
        )

    @activity.defn(name=PREPARE_SESSION_EXECUTION_ACTIVITY_NAME)
    async def prepare_session_execution(
        self,
        session_id: str,
        message_id: str,
    ) -> PiTurnPrepared:
        """Load the minimal Pi loop bootstrap payload for one claimed message."""
        prepared = await self._execution_service.prepare_session_execution(
            session_id=session_id,
            message_id=message_id,
        )
        return prepared.as_pi_turn_prepared()

    @activity.defn(name=PROVISION_SESSION_SANDBOX_ACTIVITY_NAME)
    async def provision_session_sandbox(
        self,
        session_id: str,
        message_id: str,
    ) -> None:
        """Provision or reconnect the sandbox for one prepared session turn."""
        prepared = await self._execution_service.prepare_session_execution(
            session_id=session_id,
            message_id=message_id,
        )
        started_at = time.monotonic()
        acquisition = await self._pi_tool_sandbox_executor.acquire_session_sandbox(
            prepared=prepared
        )
        await capture_event(
            "sandbox.provisioned",
            distinct_id=prepared.created_by_user_id or prepared.session_id,
            organization_id=prepared.organization_id,
            properties={
                "session_id": prepared.session_id,
                "session_sandbox_id": acquisition.session_sandbox_id,
                "duration_ms": int((time.monotonic() - started_at) * 1000),
                "was_cached": prepared.session_sandbox_id is not None,
            },
        )

    @activity.defn(name=PI_STEPPABLE_ADVANCE_ACTIVITY_NAME)
    async def pi_steppable_advance(
        self,
        request: PiSteppableAdvanceRequest,
    ) -> PiSteppableAdvanceResult:
        """Advance upstream Pi steppable RPC inside the session sandbox."""
        if self._pi_steppable_rpc_executor is None:
            raise RuntimeError("Pi steppable RPC executor is not configured.")
        heartbeat_task = asyncio.create_task(
            _heartbeat_pi_steppable_advance(
                session_id=request.state.session_id,
                message_id=request.state.message_id,
            )
        )
        try:
            prepared = await self._execution_service.prepare_session_execution(
                session_id=request.state.session_id,
                message_id=request.state.message_id,
            )
            return await self._pi_steppable_rpc_executor.advance(
                prepared=prepared,
                request=request,
            )
        finally:
            heartbeat_task.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat_task

    @activity.defn(name=RUN_PROVIDER_CALL_ACTIVITY_NAME)
    async def run_provider_call(
        self,
        session_id: str,
        message_id: str,
        request: PiProviderCallRequest,
    ) -> PiProviderCallResult:
        """Execute a Pi provider call through the Node pi-ai SDK."""
        del message_id
        if self._pi_provider_executor is None:
            raise RuntimeError("Pi provider executor is not configured.")
        heartbeat_task: asyncio.Task[None] | None = None
        if activity.in_activity():
            heartbeat_details = {"activity": RUN_PROVIDER_CALL_ACTIVITY_NAME}
            activity.heartbeat(heartbeat_details)
            heartbeat_task = asyncio.create_task(
                _heartbeat_activity_until_cancelled(
                    interval=PROVIDER_ACTIVITY_HEARTBEAT_INTERVAL.total_seconds(),
                    details=heartbeat_details,
                )
            )
        try:
            return await self._pi_provider_executor.run_provider_call(
                request,
                session_id=session_id,
            )
        except RuntimeError as exc:
            if _is_non_retryable_provider_error(str(exc)):
                raise ApplicationError(str(exc), non_retryable=True) from exc
            raise
        finally:
            if heartbeat_task is not None:
                await _cancel_background_task(heartbeat_task)

    @activity.defn(name=PERSIST_PI_PROGRESS_ACTIVITY_NAME)
    async def persist_pi_progress(
        self,
        session_id: str,
        message_id: str,
        snapshot_ref: PiWorkflowSnapshotRef,
        events: tuple[SessionTurnEvent, ...] = (),
    ) -> None:
        """Persist the snapshot ref and any emitted turn events."""
        await self._execution_service.persist_pi_progress(
            session_id=session_id,
            message_id=message_id,
            snapshot_ref=snapshot_ref,
            events=events,
        )

    @activity.defn(name=PERSIST_PI_EVENTS_ACTIVITY_NAME)
    async def persist_pi_events(
        self,
        session_id: str,
        message_id: str,
        events: tuple[SessionTurnEvent, ...],
    ) -> None:
        """Persist Pi events without changing the workflow snapshot."""
        await self._execution_service.persist_pi_events(
            session_id=session_id,
            message_id=message_id,
            events=events,
        )

    @activity.defn(name=PERSIST_EXTERNAL_TOOL_REQUEST_ACTIVITY_NAME)
    async def persist_external_tool_request(
        self,
        session_id: str,
        message_id: str,
        events: tuple[SessionTurnEvent, ...],
    ) -> None:
        """Persist a caller-executed tool request and mark the message waiting."""
        await self._execution_service.persist_external_tool_request(
            session_id=session_id,
            message_id=message_id,
            events=events,
        )

    @activity.defn(name=DELIVER_TOOL_CALL_WEBHOOK_ACTIVITY_NAME)
    async def deliver_tool_call_webhook(
        self,
        session_id: str,
        message_id: str,
        tool_call_id: str,
    ) -> None:
        """Deliver one persisted external tool-call request webhook."""
        async with self._session_factory() as session:
            await self._agent_webhook_service.deliver_tool_call_requested(
                session,
                session_id=session_id,
                message_id=message_id,
                tool_call_id=tool_call_id,
            )

    @activity.defn(name=RECORD_WEBHOOK_DELIVERY_FAILED_ACTIVITY_NAME)
    async def record_webhook_delivery_failed(
        self,
        session_id: str,
        message_id: str,
        tool_call_id: str,
        error: str,
    ) -> None:
        """Persist a diagnostic event after webhook delivery retries fail."""
        async with self._session_factory() as session:
            await self._agent_webhook_service.record_delivery_failed(
                session,
                session_id=session_id,
                message_id=message_id,
                tool_call_id=tool_call_id,
                error=error,
            )

    @activity.defn(name=RECORD_PROVIDER_COST_ACTIVITY_NAME)
    async def record_provider_cost(
        self,
        session_id: str,
        message_id: str,
        cost: PiProviderCost,
    ) -> None:
        """Persist provider cost metadata returned by the TS Pi provider activity."""
        async with self._session_factory() as session:
            attribution = await load_cost_attribution(
                session,
                session_id=session_id,
                message_id=message_id,
            )
        if attribution is None:
            return
        started_at = parse_datetime(cost.started_at)
        ended_at = parse_datetime(cost.ended_at)
        await self._cost_tracker.record_llm_call(
            attribution=attribution,
            cost=cost,
            started_at=started_at,
            ended_at=ended_at,
        )

    @activity.defn(name=RUN_TOOL_CALL_ACTIVITY_NAME)
    async def run_tool_call(
        self,
        session_id: str,
        message_id: str,
        request: PiToolExecutionRequest,
    ) -> PiCompletedToolCall:
        """Execute one prepared Pi tool call against the session sandbox."""
        if self._temporal_client is not None:
            try:
                task_token = activity.info().task_token
            except RuntimeError:
                # Unit tests call activity methods directly outside a Temporal activity
                # context. Fall back to the synchronous path in that case.
                pass
            else:
                task = asyncio.create_task(
                    self._complete_run_tool_call_async(
                        task_token=task_token,
                        session_id=session_id,
                        message_id=message_id,
                        request=request,
                    )
                )
                self._background_tool_tasks.add(task)
                task.add_done_callback(self._background_tool_tasks.discard)
                activity.raise_complete_async()

        return await self._execute_tool_call(
            session_id=session_id,
            message_id=message_id,
            request=request,
        )

    async def _complete_run_tool_call_async(
        self,
        *,
        task_token: bytes,
        session_id: str,
        message_id: str,
        request: PiToolExecutionRequest,
    ) -> None:
        if self._temporal_client is None:
            raise RuntimeError("Temporal client is required for async tool completion.")
        handle = self._temporal_client.get_async_activity_handle(task_token=task_token)
        try:
            result = await self._execute_tool_call(
                session_id=session_id,
                message_id=message_id,
                request=request,
            )
        except Exception as exc:  # noqa: BLE001 - report activity failure to Temporal.
            logger.exception(
                "run_tool_call_async_completion_failed",
                extra={
                    "session_id": session_id,
                    "message_id": message_id,
                    "tool_call_id": request.tool_call_id,
                    "tool_name": request.tool_name,
                },
            )
            try:
                await handle.fail(exc)
            except Exception:  # noqa: BLE001 - nothing else can complete the task.
                logger.exception(
                    "run_tool_call_async_failure_report_failed",
                    extra={
                        "session_id": session_id,
                        "message_id": message_id,
                        "tool_call_id": request.tool_call_id,
                        "tool_name": request.tool_name,
                    },
                )
            return
        try:
            await handle.complete(result)
        except Exception:  # noqa: BLE001 - nothing else can complete the task.
            logger.exception(
                "run_tool_call_async_success_report_failed",
                extra={
                    "session_id": session_id,
                    "message_id": message_id,
                    "tool_call_id": request.tool_call_id,
                    "tool_name": request.tool_name,
                },
            )

    async def _execute_tool_call(
        self,
        *,
        session_id: str,
        message_id: str,
        request: PiToolExecutionRequest,
    ) -> PiCompletedToolCall:
        prepared = await self._execution_service.prepare_session_execution(
            session_id=session_id,
            message_id=message_id,
        )
        is_managed_custom = any(
            tool.name == request.tool_name for tool in prepared.managed_custom_tools
        )
        try:
            return await self._pi_tool_sandbox_executor.execute_tool_call(
                prepared=prepared,
                request=request,
                raise_on_managed_custom_tool_error=is_managed_custom,
            )
        except ManagedCustomToolExecutionError as exc:
            raise ApplicationError(
                str(exc),
                {
                    "tool_call_id": exc.tool_call_id,
                    "tool_name": exc.tool_name,
                    "result": exc.result,
                    "retryable": exc.retryable,
                },
                type="ManagedCustomToolError",
                non_retryable=not exc.retryable,
            ) from exc

    @activity.defn(name=SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME)
    async def suspend_session_sandbox_if_present(
        self,
        session_id: str,
    ) -> None:
        """Pause any existing session sandbox for the given session."""
        async with self._session_factory() as session:
            result = await session.execute(
                select(SessionSandbox.id).where(SessionSandbox.session_id == session_id)
            )
            session_sandbox_id = result.scalar_one_or_none()
            attribution = await load_session_attribution(session, session_id)

        if session_sandbox_id is None:
            return
        await self._session_sandbox_manager.suspend_session_sandbox(session_sandbox_id)
        await capture_event(
            "sandbox.suspended",
            distinct_id=attribution.user_id or session_id,
            organization_id=attribution.organization_id,
            properties={
                "session_id": session_id,
                "session_sandbox_id": session_sandbox_id,
            },
        )

    @activity.defn(name=COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME)
    async def complete_processed_message(
        self,
        session_id: str,
        message_id: str,
        result: SessionTurnResult,
    ) -> MessageResponse:
        """Persist the terminal state for one claimed message."""
        response = await self._execution_service.complete_processed_message(
            session_id=session_id,
            message_id=message_id,
            result=result,
        )
        async with self._session_factory() as session:
            attribution = await load_session_attribution(session, session_id)
        await capture_event(
            "session.turn_completed",
            distinct_id=attribution.user_id or session_id,
            organization_id=attribution.organization_id,
            properties={
                "session_id": session_id,
                "message_id": message_id,
                "status": result.status,
            },
        )
        return response


_PI_STEPPABLE_HEARTBEAT_INTERVAL_SECONDS = 10


async def _heartbeat_pi_steppable_advance(
    *,
    session_id: str,
    message_id: str,
) -> None:
    """Emit Temporal heartbeats while the sandbox-side Pi RPC is in progress."""
    while True:
        _heartbeat_activity(
            {
                "phase": "pi_steppable_advance",
                "session_id": session_id,
                "message_id": message_id,
            }
        )
        await asyncio.sleep(_PI_STEPPABLE_HEARTBEAT_INTERVAL_SECONDS)


def _heartbeat_activity(details: object) -> None:
    try:
        activity.heartbeat(details)
    except RuntimeError:
        # Unit tests call activity methods directly without a Temporal activity
        # context. In production this indicates a programming error before the
        # activity starts, not a recoverable runtime condition.
        pass


def _is_non_retryable_provider_error(message: str) -> bool:
    """Best-effort classification for permanent provider-call failures."""
    normalized = message.lower()
    non_retryable_markers = (
        " 400 ",
        "status 400",
        "status: 400",
        "http 400",
        " 401 ",
        "status 401",
        "status: 401",
        "http 401",
        " 403 ",
        "status 403",
        "status: 403",
        "http 403",
        " 404 ",
        "status 404",
        "status: 404",
        "http 404",
        "api key",
        "unauthorized",
        "forbidden",
        "permission denied",
        "invalid request",
        "context length",
        "context window",
        "maximum context",
        "input exceeds",
        "model not found",
    )
    return any(marker in normalized for marker in non_retryable_markers)
