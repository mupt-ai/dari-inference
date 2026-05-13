"""Temporal workflow for durable dashboard starter-agent publishing."""

from __future__ import annotations

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy

with workflow.unsafe.imports_passed_through():
    from agent_host.application import STARTER_AGENT_WORKFLOW_NAME
    from agent_host.contracts import StarterAgentPublishWorkflowInput
    from app.activity_names import (
        MARK_STARTER_AGENT_PUBLISH_FAILED_ACTIVITY_NAME,
        PUBLISH_STARTER_AGENT_ACTIVITY_NAME,
    )


@workflow.defn(name=STARTER_AGENT_WORKFLOW_NAME)
class StarterAgentPublishWorkflow:
    """One durable workflow that publishes the starter agent's first version."""

    @workflow.run
    async def run(self, input: StarterAgentPublishWorkflowInput) -> str:
        """Publish the starter agent and return the active version id."""
        try:
            return await workflow.execute_activity(
                PUBLISH_STARTER_AGENT_ACTIVITY_NAME,
                args=[input.agent_id, input.organization_id, input.user_id],
                result_type=str,
                start_to_close_timeout=timedelta(minutes=30),
                schedule_to_close_timeout=timedelta(minutes=45),
                retry_policy=RetryPolicy(
                    initial_interval=timedelta(seconds=5),
                    backoff_coefficient=2.0,
                    maximum_interval=timedelta(minutes=2),
                    maximum_attempts=5,
                ),
                task_queue=input.activity_task_queue,
            )
        except Exception as exc:
            await workflow.execute_activity(
                MARK_STARTER_AGENT_PUBLISH_FAILED_ACTIVITY_NAME,
                args=[
                    input.agent_id,
                    input.organization_id,
                    _failure_reason(exc),
                ],
                start_to_close_timeout=timedelta(seconds=30),
                schedule_to_close_timeout=timedelta(minutes=2),
                retry_policy=RetryPolicy(
                    initial_interval=timedelta(seconds=1),
                    backoff_coefficient=2.0,
                    maximum_interval=timedelta(seconds=10),
                    maximum_attempts=5,
                ),
                task_queue=input.activity_task_queue,
            )
            raise


def _failure_reason(exc: BaseException) -> str:
    cause = exc.__cause__
    if cause is not None:
        return str(cause) or type(cause).__name__
    return str(exc) or type(exc).__name__
