"""Typed wrappers around Temporal activities used by the session workflow."""

from __future__ import annotations

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy

from agent_host.contracts import (
    ClaimedQueuedMessage,
    RuntimeCompletedToolCall,
    RuntimeLlmCallRequest,
    RuntimeLlmCallResult,
    RuntimeLlmCost,
    RuntimeAdvanceRequest,
    RuntimeAdvanceResult,
    RuntimeToolCallRequest,
    RuntimeTurnPrepared,
    RuntimeStateRef,
    SessionTurnEvent,
    SessionTurnResult,
)
from app.activity_names import (
    CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
    COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME,
    DELIVER_TOOL_CALL_WEBHOOK_ACTIVITY_NAME,
    PERSIST_EXTERNAL_TOOL_REQUEST_ACTIVITY_NAME,
    PERSIST_RUNTIME_EVENTS_ACTIVITY_NAME,
    PERSIST_RUNTIME_PROGRESS_ACTIVITY_NAME,
    RUNTIME_ADVANCE_ACTIVITY_NAME,
    PREPARE_SESSION_EXECUTION_ACTIVITY_NAME,
    PROVISION_SESSION_SANDBOX_ACTIVITY_NAME,
    RECORD_PROVIDER_COST_ACTIVITY_NAME,
    RECORD_WEBHOOK_DELIVERY_FAILED_ACTIVITY_NAME,
    RUN_PROVIDER_CALL_ACTIVITY_NAME,
    RUN_TOOL_CALL_ACTIVITY_NAME,
    SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME,
)
from app.workflow.activities.retry_policies import (
    DB_ACTIVITY_RETRY_POLICY,
    SANDBOX_LIFECYCLE_ACTIVITY_RETRY_POLICY,
    SINGLE_ATTEMPT_ACTIVITY_RETRY_POLICY,
)
from app.workflow.activities.timeouts import (
    CLAIM_ACTIVITY_TIMEOUT,
    CLAIM_SCHEDULE_TIMEOUT,
    PERSIST_ACTIVITY_TIMEOUT,
    PERSIST_SCHEDULE_TIMEOUT,
    PI_ACTIVITY_TIMEOUT,
    PI_HEARTBEAT_TIMEOUT,
    PI_SCHEDULE_TIMEOUT,
    PREPARE_ACTIVITY_TIMEOUT,
    PREPARE_SCHEDULE_TIMEOUT,
    PROVIDER_ACTIVITY_HEARTBEAT_TIMEOUT,
)

WEBHOOK_DELIVERY_RETRY_POLICY = RetryPolicy(
    initial_interval=timedelta(seconds=2),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(seconds=30),
    maximum_attempts=5,
)
WEBHOOK_DELIVERY_ACTIVITY_TIMEOUT = timedelta(seconds=15)
WEBHOOK_DELIVERY_SCHEDULE_TIMEOUT = timedelta(minutes=2)


class SessionWorkflowActivityClient:
    """Small, auditable boundary for all session-workflow activity options."""

    async def claim_next_queued_message(
        self,
        session_id: str,
    ) -> ClaimedQueuedMessage | None:
        return await workflow.execute_activity(
            CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
            session_id,
            result_type=ClaimedQueuedMessage,
            start_to_close_timeout=CLAIM_ACTIVITY_TIMEOUT,
            schedule_to_close_timeout=CLAIM_SCHEDULE_TIMEOUT,
            retry_policy=DB_ACTIVITY_RETRY_POLICY,
        )

    async def prepare_session_execution(
        self,
        *,
        session_id: str,
        message_id: str,
    ) -> RuntimeTurnPrepared:
        return await workflow.execute_activity(
            PREPARE_SESSION_EXECUTION_ACTIVITY_NAME,
            args=[session_id, message_id],
            result_type=RuntimeTurnPrepared,
            start_to_close_timeout=PREPARE_ACTIVITY_TIMEOUT,
            schedule_to_close_timeout=PREPARE_SCHEDULE_TIMEOUT,
            retry_policy=DB_ACTIVITY_RETRY_POLICY,
        )

    async def provision_session_sandbox(
        self,
        *,
        session_id: str,
        message_id: str,
    ) -> None:
        await workflow.execute_activity(
            PROVISION_SESSION_SANDBOX_ACTIVITY_NAME,
            args=[session_id, message_id],
            start_to_close_timeout=PI_ACTIVITY_TIMEOUT,
            schedule_to_close_timeout=PI_SCHEDULE_TIMEOUT,
            retry_policy=SANDBOX_LIFECYCLE_ACTIVITY_RETRY_POLICY,
        )

    async def runtime_advance(
        self,
        request: RuntimeAdvanceRequest,
    ) -> RuntimeAdvanceResult:
        return await workflow.execute_activity(
            RUNTIME_ADVANCE_ACTIVITY_NAME,
            request,
            result_type=RuntimeAdvanceResult,
            start_to_close_timeout=PI_ACTIVITY_TIMEOUT,
            schedule_to_close_timeout=PI_SCHEDULE_TIMEOUT,
            heartbeat_timeout=PI_HEARTBEAT_TIMEOUT,
            retry_policy=SINGLE_ATTEMPT_ACTIVITY_RETRY_POLICY,
        )

    async def persist_runtime_progress(
        self,
        *,
        session_id: str,
        message_id: str,
        state_ref: RuntimeStateRef | None,
        events: tuple[SessionTurnEvent, ...],
    ) -> None:
        await workflow.execute_activity(
            PERSIST_RUNTIME_PROGRESS_ACTIVITY_NAME,
            args=[session_id, message_id, state_ref, events],
            start_to_close_timeout=PERSIST_ACTIVITY_TIMEOUT,
            schedule_to_close_timeout=PERSIST_SCHEDULE_TIMEOUT,
            retry_policy=DB_ACTIVITY_RETRY_POLICY,
        )

    async def persist_runtime_events(
        self,
        *,
        session_id: str,
        message_id: str,
        events: tuple[SessionTurnEvent, ...],
    ) -> None:
        await workflow.execute_activity(
            PERSIST_RUNTIME_EVENTS_ACTIVITY_NAME,
            args=[session_id, message_id, events],
            start_to_close_timeout=PERSIST_ACTIVITY_TIMEOUT,
            schedule_to_close_timeout=PERSIST_SCHEDULE_TIMEOUT,
            retry_policy=DB_ACTIVITY_RETRY_POLICY,
        )

    async def persist_external_tool_request(
        self,
        *,
        session_id: str,
        message_id: str,
        events: tuple[SessionTurnEvent, ...],
    ) -> None:
        await workflow.execute_activity(
            PERSIST_EXTERNAL_TOOL_REQUEST_ACTIVITY_NAME,
            args=[session_id, message_id, events],
            start_to_close_timeout=PERSIST_ACTIVITY_TIMEOUT,
            schedule_to_close_timeout=PERSIST_SCHEDULE_TIMEOUT,
            retry_policy=DB_ACTIVITY_RETRY_POLICY,
        )

    async def deliver_tool_call_webhook(
        self,
        *,
        session_id: str,
        message_id: str,
        tool_call_id: str,
    ) -> None:
        await workflow.execute_activity(
            DELIVER_TOOL_CALL_WEBHOOK_ACTIVITY_NAME,
            args=[session_id, message_id, tool_call_id],
            start_to_close_timeout=WEBHOOK_DELIVERY_ACTIVITY_TIMEOUT,
            schedule_to_close_timeout=WEBHOOK_DELIVERY_SCHEDULE_TIMEOUT,
            retry_policy=WEBHOOK_DELIVERY_RETRY_POLICY,
        )

    async def record_webhook_delivery_failed(
        self,
        *,
        session_id: str,
        message_id: str,
        tool_call_id: str,
        error: str,
    ) -> None:
        await workflow.execute_activity(
            RECORD_WEBHOOK_DELIVERY_FAILED_ACTIVITY_NAME,
            args=[session_id, message_id, tool_call_id, error],
            start_to_close_timeout=PERSIST_ACTIVITY_TIMEOUT,
            schedule_to_close_timeout=PERSIST_SCHEDULE_TIMEOUT,
            retry_policy=DB_ACTIVITY_RETRY_POLICY,
        )

    async def record_provider_cost(
        self,
        *,
        session_id: str,
        message_id: str,
        cost: RuntimeLlmCost,
    ) -> None:
        await workflow.execute_activity(
            RECORD_PROVIDER_COST_ACTIVITY_NAME,
            args=[session_id, message_id, cost],
            start_to_close_timeout=PERSIST_ACTIVITY_TIMEOUT,
            schedule_to_close_timeout=PERSIST_SCHEDULE_TIMEOUT,
            retry_policy=DB_ACTIVITY_RETRY_POLICY,
        )

    async def run_provider_call(
        self,
        *,
        session_id: str,
        message_id: str,
        request: RuntimeLlmCallRequest,
        retry_policy: RetryPolicy,
        start_to_close_timeout: timedelta,
        schedule_to_close_timeout: timedelta,
    ) -> RuntimeLlmCallResult:
        return await workflow.execute_activity(
            RUN_PROVIDER_CALL_ACTIVITY_NAME,
            args=[session_id, message_id, request],
            result_type=RuntimeLlmCallResult,
            start_to_close_timeout=start_to_close_timeout,
            schedule_to_close_timeout=schedule_to_close_timeout,
            heartbeat_timeout=PROVIDER_ACTIVITY_HEARTBEAT_TIMEOUT,
            retry_policy=retry_policy,
        )

    async def run_tool_call(
        self,
        *,
        session_id: str,
        message_id: str,
        request: RuntimeToolCallRequest,
        start_to_close_timeout: timedelta,
        schedule_to_close_timeout: timedelta,
        retry_policy: RetryPolicy,
    ) -> RuntimeCompletedToolCall:
        return await workflow.execute_activity(
            RUN_TOOL_CALL_ACTIVITY_NAME,
            args=[session_id, message_id, request],
            result_type=RuntimeCompletedToolCall,
            start_to_close_timeout=start_to_close_timeout,
            schedule_to_close_timeout=schedule_to_close_timeout,
            retry_policy=retry_policy,
        )

    async def suspend_session_sandbox_if_present(self, session_id: str) -> None:
        await workflow.execute_activity(
            SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME,
            session_id,
            start_to_close_timeout=PERSIST_ACTIVITY_TIMEOUT,
            schedule_to_close_timeout=PERSIST_SCHEDULE_TIMEOUT,
            retry_policy=SANDBOX_LIFECYCLE_ACTIVITY_RETRY_POLICY,
        )

    async def complete_processed_message(
        self,
        *,
        session_id: str,
        message_id: str,
        result: SessionTurnResult,
    ) -> None:
        await workflow.execute_activity(
            COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME,
            args=[session_id, message_id, result],
            start_to_close_timeout=CLAIM_ACTIVITY_TIMEOUT,
            schedule_to_close_timeout=CLAIM_SCHEDULE_TIMEOUT,
            retry_policy=DB_ACTIVITY_RETRY_POLICY,
        )
