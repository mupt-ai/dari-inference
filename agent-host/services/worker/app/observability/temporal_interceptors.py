"""Temporal worker interceptors for user-error translation and Sentry."""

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

from agent_host.application import ExpectedUserError


class UserErrorTranslationInterceptor(ActivityInboundInterceptor):
    """Turn ``ExpectedUserError`` into a non-retryable ``ApplicationError``.

    Why: errors that trace back to the user's manifest, credentials, or
    session state should surface as a failed turn the user can see, not as
    retried activity attempts that also page on-call through Sentry.
    """

    async def execute_activity(self, input: ExecuteActivityInput) -> Any:
        try:
            return await super().execute_activity(input)
        except ExpectedUserError as exc:
            raise ApplicationError(
                str(exc),
                type=type(exc).__name__,
                non_retryable=True,
            ) from exc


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
    """Worker-level interceptor chaining user-error translation and Sentry."""

    def intercept_activity(
        self, next: ActivityInboundInterceptor
    ) -> ActivityInboundInterceptor:
        # Sentry wraps translation so its filter sees the translated
        # ApplicationError(non_retryable=True) and skips user-attributable noise.
        return SentryActivityInterceptor(UserErrorTranslationInterceptor(next))


def _should_report(exc: BaseException, attempt: int) -> bool:
    """Skip Sentry noise for retry-in-flight and user-attributable failures."""
    if isinstance(exc, ApplicationError):
        if exc.non_retryable:
            return False
        if attempt < 3:
            return False
    return True
