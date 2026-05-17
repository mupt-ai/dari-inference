from __future__ import annotations

from typing import Any, cast
from unittest.mock import MagicMock, patch

import pytest
from temporalio.exceptions import ApplicationError
from temporalio.worker import ActivityInboundInterceptor

from agent_host.application.errors import (
    OrganizationCredentialNotFoundError,
    SessionNotFoundError,
)
from app.observability.temporal_interceptors import (
    SentryActivityInterceptor,
    SentryWorkerInterceptor,
    UserErrorTranslationInterceptor,
    _should_report,
)


class _RaisingInterceptor(ActivityInboundInterceptor):
    def __init__(self, exc: BaseException) -> None:
        self._exc = exc

    async def execute_activity(self, input: Any) -> Any:
        del input
        raise self._exc


def test_should_report_skips_non_retryable_application_error() -> None:
    assert not _should_report(
        ApplicationError("bad manifest", non_retryable=True), attempt=1
    )
    assert not _should_report(
        ApplicationError("bad manifest", non_retryable=True), attempt=5
    )


def test_should_report_skips_retryable_inflight_but_reports_final_attempt() -> None:
    retryable = ApplicationError("temp blip", non_retryable=False)
    assert not _should_report(retryable, attempt=1)
    assert _should_report(retryable, attempt=3)


def test_should_report_reports_unclassified_exceptions() -> None:
    assert _should_report(TypeError("programmer error"), attempt=1)


@pytest.mark.asyncio
async def test_translation_wraps_expected_user_error_as_non_retryable() -> None:
    interceptor = UserErrorTranslationInterceptor(
        _RaisingInterceptor(SessionNotFoundError("Unknown session 'sess_x'."))
    )
    with pytest.raises(ApplicationError) as excinfo:
        await interceptor.execute_activity(input=cast(Any, object()))
    assert excinfo.value.non_retryable is True
    assert excinfo.value.type == "SessionNotFoundError"
    assert "Unknown session 'sess_x'." in str(excinfo.value)


@pytest.mark.asyncio
async def test_translation_wraps_credential_error() -> None:
    interceptor = UserErrorTranslationInterceptor(
        _RaisingInterceptor(
            OrganizationCredentialNotFoundError(
                "Missing credentials for this organization: OPENROUTER_API_KEY"
            )
        )
    )
    with pytest.raises(ApplicationError) as excinfo:
        await interceptor.execute_activity(input=cast(Any, object()))
    assert excinfo.value.non_retryable is True
    assert excinfo.value.type == "OrganizationCredentialNotFoundError"


@pytest.mark.asyncio
async def test_translation_lets_programmer_errors_propagate() -> None:
    interceptor = UserErrorTranslationInterceptor(
        _RaisingInterceptor(TypeError("programmer error"))
    )
    with pytest.raises(TypeError, match="programmer error"):
        await interceptor.execute_activity(input=cast(Any, object()))


@pytest.mark.asyncio
async def test_sentry_does_not_capture_non_retryable_application_error() -> None:
    parent = _RaisingInterceptor(
        ApplicationError(
            "bad manifest", non_retryable=True, type="ManifestValidationError"
        )
    )
    interceptor = SentryActivityInterceptor(parent)
    activity_info = MagicMock()
    activity_info.activity_type = "prepare_session_execution"
    activity_info.workflow_id = "wf_1"
    activity_info.activity_id = "act_1"
    activity_info.attempt = 1

    with (
        patch(
            "app.observability.temporal_interceptors.activity.info",
            return_value=activity_info,
        ),
        patch(
            "app.observability.temporal_interceptors.sentry_sdk.start_transaction"
        ) as start_transaction,
        patch(
            "app.observability.temporal_interceptors.sentry_sdk.capture_exception"
        ) as capture_exception,
    ):
        start_transaction.return_value.__enter__.return_value = MagicMock()
        start_transaction.return_value.__exit__ = MagicMock(return_value=False)
        with pytest.raises(ApplicationError):
            await interceptor.execute_activity(input=cast(Any, object()))

    capture_exception.assert_not_called()


@pytest.mark.asyncio
async def test_sentry_captures_reportable_activity_errors() -> None:
    parent = _RaisingInterceptor(TypeError("programmer error"))
    interceptor = SentryActivityInterceptor(parent)
    activity_info = MagicMock()
    activity_info.activity_type = "prepare_session_execution"
    activity_info.workflow_id = "wf_1"
    activity_info.activity_id = "act_1"
    activity_info.attempt = 3

    with (
        patch(
            "app.observability.temporal_interceptors.activity.info",
            return_value=activity_info,
        ),
        patch(
            "app.observability.temporal_interceptors.sentry_sdk.start_transaction"
        ) as start_transaction,
        patch(
            "app.observability.temporal_interceptors.sentry_sdk.new_scope"
        ) as new_scope,
        patch(
            "app.observability.temporal_interceptors.sentry_sdk.capture_exception"
        ) as capture_exception,
    ):
        transaction = MagicMock()
        scope = MagicMock()
        start_transaction.return_value.__enter__.return_value = transaction
        start_transaction.return_value.__exit__ = MagicMock(return_value=False)
        new_scope.return_value.__enter__.return_value = scope
        new_scope.return_value.__exit__ = MagicMock(return_value=False)

        with pytest.raises(TypeError, match="programmer error"):
            await interceptor.execute_activity(input=cast(Any, object()))

    capture_exception.assert_called_once()
    scope.set_tag.assert_any_call("temporal.activity_type", "prepare_session_execution")
    scope.set_tag.assert_any_call("temporal.workflow_id", "wf_1")
    scope.set_tag.assert_any_call("temporal.attempt", 3)


def test_worker_interceptor_chains_translation_inside_sentry() -> None:
    parent = _RaisingInterceptor(RuntimeError("unused"))
    intercepted = SentryWorkerInterceptor().intercept_activity(parent)

    assert isinstance(intercepted, SentryActivityInterceptor)
    assert isinstance(intercepted.next, UserErrorTranslationInterceptor)
    assert intercepted.next.next is parent
