"""Temporal workflow for durable session ownership and queued turn draining."""

from __future__ import annotations

import asyncio
from datetime import timedelta

from temporalio import workflow
from temporalio.exceptions import (
    ActivityError,
    ApplicationError,
    CancelledError,
    ChildWorkflowError,
)

from app.workflow.actions import (
    DEFAULT_CONTINUE_AS_NEW_AFTER_MESSAGES,
    DEFAULT_IDLE_TIMEOUT_SECONDS,
)
from app.workflow.retry_policies import (
    DB_ACTIVITY_RETRY_POLICY,
    SANDBOX_LIFECYCLE_ACTIVITY_RETRY_POLICY,
)
from app.workflow.timeouts import (
    CLAIM_ACTIVITY_TIMEOUT,
    CLAIM_SCHEDULE_TIMEOUT,
    PERSIST_ACTIVITY_TIMEOUT,
    PERSIST_SCHEDULE_TIMEOUT,
    PI_ACTIVITY_TIMEOUT,
    PI_SCHEDULE_TIMEOUT,
    PREPARE_ACTIVITY_TIMEOUT,
    PREPARE_SCHEDULE_TIMEOUT,
)

with workflow.unsafe.imports_passed_through():
    from agent_host.application import (
        PI_LOOP_WORKFLOW_NAME,
        SESSION_WORKFLOW_NAME,
        SESSION_WORKFLOW_SHUTDOWN_SIGNAL,
        SESSION_WORKFLOW_STATE_QUERY,
        SESSION_WORKFLOW_WAKE_SIGNAL,
    )
    from agent_host.contracts import (
        ClaimedQueuedMessage,
        PiLoopPreparedTurn,
        PiLoopWorkflowInput,
        PiManagedCustomTool,
        PiManagedSkill,
        PiWorkflowSnapshotRef,
        SessionTurnResult,
        SessionWorkflowInput,
        SessionWorkflowState,
        SessionWorkflowWakeSignal,
    )
    from app.activity_names import (
        CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
        COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME,
        PREPARE_SESSION_EXECUTION_ACTIVITY_NAME,
        PROVISION_SESSION_SANDBOX_ACTIVITY_NAME,
        SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME,
    )

_TEMPORAL_TYPE_HINT_IMPORTS = (
    PiLoopPreparedTurn,
    PiLoopWorkflowInput,
    PiManagedCustomTool,
    PiManagedSkill,
    PiWorkflowSnapshotRef,
)


CONTINUE_AS_NEW_PATCH_ID = "session_workflow_continue_as_new"


def _is_non_retryable_failure(exc: BaseException) -> bool:
    """True iff the cause chain contains ``ApplicationError(non_retryable=True)``."""
    current: BaseException | None = exc
    while current is not None:
        if isinstance(current, ApplicationError) and current.non_retryable:
            return True
        current = current.__cause__
    return False


def _build_pi_loop_workflow_id(prepared: PiLoopPreparedTurn) -> str:
    """Return a deterministic child workflow id for one message attempt."""
    return f"pi-loop-{prepared.session_id}-{prepared.message_id}-{prepared.attempt}"


def _extract_failure_error(exc: BaseException) -> dict[str, object]:
    """Unwrap a Temporal failure cause chain into a user-facing error payload.

    Temporal wraps the real failure inside one or more ``ActivityError`` layers
    whose ``str()`` is just ``"Activity task failed"``. Walk ``__cause__`` to
    reach the innermost failure (usually an ``ApplicationError`` carrying the
    message from the activity) and surface that as the user-visible ``message``.
    """
    chain: list[BaseException] = []
    current: BaseException | None = exc
    while current is not None:
        chain.append(current)
        current = current.__cause__

    root: BaseException = chain[-1]
    for link in reversed(chain):
        if isinstance(link, ApplicationError):
            root = link
            break

    message = getattr(root, "message", None) or str(root) or type(root).__name__
    if isinstance(root, ApplicationError) and root.type:
        error_type = root.type
    else:
        error_type = type(root).__name__

    payload: dict[str, object] = {
        "type": error_type,
        "message": message,
    }
    if isinstance(root, ApplicationError):
        payload["non_retryable"] = root.non_retryable
    for link in chain:
        if isinstance(link, ActivityError):
            payload["activity"] = link.activity_type
            break

    cause_chain: list[dict[str, str]] = []
    seen_messages: set[str] = set()
    for link in chain:
        link_message = getattr(link, "message", None) or str(link)
        if not link_message or link_message in seen_messages:
            continue
        seen_messages.add(link_message)
        cause_chain.append({"type": type(link).__name__, "message": link_message})
    if len(cause_chain) > 1:
        payload["cause_chain"] = cause_chain

    return payload


# Workflow versioning rule:
# Every behavioral change that alters the sequence of activities, commands,
# signals, or state transitions MUST be gated behind workflow.patched(...)
# with a new patch id. Purely additive changes (new signals, new query fields)
# do not need a patch. When all runs older than a patch have completed, call
# workflow.deprecate_patch(patch_id) and then remove the guard.


@workflow.defn(name=SESSION_WORKFLOW_NAME)
class SessionWorkflow:
    """One durable workflow that owns one session's queued execution."""

    def __init__(self) -> None:
        self._session_id: str | None = None
        self._pi_kernel_task_queue: str | None = None
        self._activity_task_queue: str | None = None
        self._wake_count = 0
        self._shutdown_requested = False
        self._current_message_id: str | None = None
        self._processed_message_count = 0

    @workflow.signal(name=SESSION_WORKFLOW_WAKE_SIGNAL)
    def wake(self, signal: SessionWorkflowWakeSignal) -> None:
        """Record that new work has arrived for this workflow."""
        del signal
        self._wake_count += 1

    @workflow.signal(name=SESSION_WORKFLOW_SHUTDOWN_SIGNAL)
    def shutdown(self) -> None:
        """Terminate the workflow immediately after the current task boundary."""
        self._shutdown_requested = True

    @workflow.query(name=SESSION_WORKFLOW_STATE_QUERY)
    def get_state(self) -> SessionWorkflowState:
        """Expose current workflow state for tests and observability."""
        return SessionWorkflowState(
            session_id=self._session_id,
            wake_count=self._wake_count,
            shutdown_requested=self._shutdown_requested,
            current_message_id=self._current_message_id,
            processed_message_count=self._processed_message_count,
        )

    @workflow.run
    async def run(self, input: SessionWorkflowInput) -> str:
        """Drain queued messages on wake, then return to idle waiting."""
        self._session_id = input.session_id
        self._pi_kernel_task_queue = (
            input.pi_kernel_task_queue or "dari-pi-kernel-default"
        )
        self._activity_task_queue = input.activity_task_queue or "dari-sessions"
        idle_timeout_seconds = (
            input.idle_timeout_seconds or DEFAULT_IDLE_TIMEOUT_SECONDS
        )
        idle_timeout = timedelta(seconds=idle_timeout_seconds)
        continue_as_new_after_messages = (
            input.continue_as_new_after_messages
            or DEFAULT_CONTINUE_AS_NEW_AFTER_MESSAGES
        )
        observed_wake_count = self._wake_count
        if observed_wake_count > 0:
            observed_wake_count -= 1

        while True:
            if self._shutdown_requested:
                await self._suspend_session_sandbox_if_present()
                return "shutdown"

            if self._wake_count == observed_wake_count:
                try:
                    await workflow.wait_condition(
                        lambda: (
                            self._shutdown_requested
                            or self._wake_count != observed_wake_count
                        ),
                        timeout=idle_timeout,
                    )
                except TimeoutError:
                    await self._suspend_session_sandbox_if_present()
                    return "idle_timeout"

                if self._shutdown_requested:
                    await self._suspend_session_sandbox_if_present()
                    return "shutdown"

            observed_wake_count = self._wake_count
            await self._drain_queued_messages()

            if (
                workflow.patched(CONTINUE_AS_NEW_PATCH_ID)
                and self._processed_message_count >= continue_as_new_after_messages
            ):
                workflow.continue_as_new(
                    SessionWorkflowInput(
                        session_id=self._session_id,
                        idle_timeout_seconds=idle_timeout_seconds,
                        pi_kernel_task_queue=self._pi_kernel_task_queue,
                        continue_as_new_after_messages=(continue_as_new_after_messages),
                        activity_task_queue=self._activity_task_queue,
                    )
                )

    async def _drain_queued_messages(self) -> None:
        assert self._session_id is not None

        while not self._shutdown_requested:
            message = await workflow.execute_activity(
                CLAIM_NEXT_QUEUED_MESSAGE_ACTIVITY_NAME,
                self._session_id,
                result_type=ClaimedQueuedMessage,
                start_to_close_timeout=CLAIM_ACTIVITY_TIMEOUT,
                schedule_to_close_timeout=CLAIM_SCHEDULE_TIMEOUT,
                retry_policy=DB_ACTIVITY_RETRY_POLICY,
            )
            if message is None:
                return

            self._current_message_id = message.message_id
            result = await self._run_externalized_kernel_turn(
                session_id=message.session_id,
                message_id=message.message_id,
            )
            try:
                await workflow.execute_activity(
                    COMPLETE_PROCESSED_MESSAGE_ACTIVITY_NAME,
                    args=[message.session_id, message.message_id, result],
                    start_to_close_timeout=CLAIM_ACTIVITY_TIMEOUT,
                    schedule_to_close_timeout=CLAIM_SCHEDULE_TIMEOUT,
                    retry_policy=DB_ACTIVITY_RETRY_POLICY,
                )
            except (ActivityError, ApplicationError) as exc:
                if not _is_non_retryable_failure(exc):
                    raise
                # Session/message state was torn down under us (e.g. the user
                # deleted the session mid-run). Drop the message and let the
                # drain loop continue; subsequent claims will return None.
                workflow.logger.warning(
                    "complete_processed_message_user_error",
                    extra={
                        "session_id": message.session_id,
                        "message_id": message.message_id,
                        "error": _extract_failure_error(exc),
                    },
                )
            self._processed_message_count += 1
            self._current_message_id = None

    async def _run_externalized_kernel_turn(
        self,
        *,
        session_id: str,
        message_id: str,
    ) -> SessionTurnResult:
        assert self._pi_kernel_task_queue is not None

        try:
            prepared = await workflow.execute_activity(
                PREPARE_SESSION_EXECUTION_ACTIVITY_NAME,
                args=[session_id, message_id],
                result_type=PiLoopPreparedTurn,
                start_to_close_timeout=PREPARE_ACTIVITY_TIMEOUT,
                schedule_to_close_timeout=PREPARE_SCHEDULE_TIMEOUT,
                retry_policy=DB_ACTIVITY_RETRY_POLICY,
            )
            await workflow.execute_activity(
                PROVISION_SESSION_SANDBOX_ACTIVITY_NAME,
                args=[session_id, message_id],
                start_to_close_timeout=PI_ACTIVITY_TIMEOUT,
                schedule_to_close_timeout=PI_SCHEDULE_TIMEOUT,
                retry_policy=SANDBOX_LIFECYCLE_ACTIVITY_RETRY_POLICY,
            )
            if self._activity_task_queue is None:
                raise RuntimeError("Session workflow activity task queue is not set.")
            child = await workflow.start_child_workflow(
                PI_LOOP_WORKFLOW_NAME,
                PiLoopWorkflowInput(
                    prepared=prepared,
                    activity_task_queue=self._activity_task_queue,
                ),
                id=_build_pi_loop_workflow_id(prepared),
                task_queue=self._pi_kernel_task_queue,
                result_type=SessionTurnResult,
                execution_timeout=PI_SCHEDULE_TIMEOUT,
            )
            child_task = asyncio.ensure_future(child)
            shutdown_task = asyncio.create_task(
                workflow.wait_condition(lambda: self._shutdown_requested)
            )
            done, pending = await workflow.wait(
                [child_task, shutdown_task],
                return_when="FIRST_COMPLETED",
            )
            for task in pending:
                task.cancel()
            if shutdown_task in done:
                await child.cancel()
                raise CancelledError("PI loop child workflow cancelled after shutdown")
            return child_task.result()
        except (
            ActivityError,
            ApplicationError,
            CancelledError,
            ChildWorkflowError,
            TimeoutError,
            RuntimeError,
        ) as exc:
            error_payload = _extract_failure_error(exc)
            workflow.logger.exception(
                "session_workflow_turn_failed",
                extra={
                    "session_id": session_id,
                    "message_id": message_id,
                    "error_type": error_payload.get("type"),
                    "error_activity": error_payload.get("activity"),
                },
            )
            await self._suspend_session_sandbox_if_present()
            return SessionTurnResult(
                status="failed",
                output={"error": error_payload},
            )

    async def _suspend_session_sandbox_if_present(self) -> None:
        if self._session_id is None:
            return
        try:
            await workflow.execute_activity(
                SUSPEND_SESSION_SANDBOX_IF_PRESENT_ACTIVITY_NAME,
                self._session_id,
                start_to_close_timeout=PERSIST_ACTIVITY_TIMEOUT,
                schedule_to_close_timeout=PERSIST_SCHEDULE_TIMEOUT,
                retry_policy=SANDBOX_LIFECYCLE_ACTIVITY_RETRY_POLICY,
            )
        except Exception:
            # Cleanup path — don't mask the original failure that triggered
            # suspension, but surface the sandbox leak in logs + metrics.
            workflow.logger.exception(
                "session_sandbox_suspend_failed",
                extra={"session_id": self._session_id},
            )
            return
