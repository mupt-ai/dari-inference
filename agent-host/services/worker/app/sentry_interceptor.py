"""Temporal worker interceptor that forwards activity errors to Sentry."""

from __future__ import annotations

from typing import Any

import sentry_sdk
from temporalio import activity
from temporalio.exceptions import ApplicationError
from temporalio.worker import (
    ActivityInboundInterceptor,
    ExecuteActivityInput,
    Interceptor,
)


class SentryActivityInterceptor(ActivityInboundInterceptor):
    """Wrap each activity in a Sentry transaction and capture failures."""

    async def execute_activity(self, input: ExecuteActivityInput) -> Any:
        info = activity.info()
        with sentry_sdk.start_transaction(
            op="temporal.activity",
            name=info.activity_type,
        ) as transaction:
            transaction.set_tag("temporal.workflow_id", info.workflow_id)
            transaction.set_tag("temporal.activity_id", info.activity_id)
            transaction.set_tag("temporal.attempt", info.attempt)
            try:
                return await super().execute_activity(input)
            except Exception as exc:
                if _should_report(exc, info.attempt):
                    with sentry_sdk.new_scope() as scope:
                        scope.set_tag("temporal.activity_type", info.activity_type)
                        scope.set_tag("temporal.workflow_id", info.workflow_id)
                        scope.set_tag("temporal.attempt", info.attempt)
                        sentry_sdk.capture_exception(exc)
                raise


class SentryWorkerInterceptor(Interceptor):
    """Worker-level interceptor installing the Sentry activity wrapper."""

    def intercept_activity(
        self, next: ActivityInboundInterceptor
    ) -> ActivityInboundInterceptor:
        return SentryActivityInterceptor(next)


def _should_report(exc: BaseException, attempt: int) -> bool:
    """Skip Sentry noise for retryable failures except on the final attempt."""
    if isinstance(exc, ApplicationError) and not exc.non_retryable and attempt < 3:
        return False
    return True
