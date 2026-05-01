"""Retry policies for session workflow activities."""

from __future__ import annotations

from datetime import timedelta

from temporalio.common import RetryPolicy

from agent_host.contracts import ManifestLlmRetryPolicy

DB_ACTIVITY_RETRY_POLICY = RetryPolicy(
    initial_interval=timedelta(seconds=1),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(seconds=10),
    maximum_attempts=5,
)
SANDBOX_LIFECYCLE_ACTIVITY_RETRY_POLICY = RetryPolicy(
    initial_interval=timedelta(seconds=2),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(seconds=30),
    maximum_attempts=3,
)
# Provider requests, compaction calls, tool execution, and PI step advancement can
# create duplicate external side effects, costs, snapshots, or next actions if
# Temporal retries them automatically. Keep them single-attempt until they are
# backed by durable idempotency keys. LLM provider requests are the exception: the
# manifest's llm.retry_policy is converted to a Temporal RetryPolicy per turn.
SINGLE_ATTEMPT_ACTIVITY_RETRY_POLICY = RetryPolicy(maximum_attempts=1)


def llm_provider_retry_policy_from_json(value: object) -> RetryPolicy:
    """Build the Temporal retry policy for PI LLM provider-call activities."""
    policy = _llm_retry_policy_contract_from_json(value)
    return RetryPolicy(
        initial_interval=timedelta(seconds=policy.initial_interval_seconds),
        backoff_coefficient=policy.backoff_coefficient,
        maximum_interval=timedelta(seconds=policy.maximum_interval_seconds),
        maximum_attempts=policy.maximum_attempts,
    )


def llm_provider_schedule_to_close_timeout(
    *,
    retry_policy: RetryPolicy,
    per_attempt_timeout: timedelta,
    buffer: timedelta = timedelta(seconds=10),
) -> timedelta:
    """Return a schedule-to-close timeout large enough for all retry attempts."""
    maximum_attempts = retry_policy.maximum_attempts or 1
    return (
        per_attempt_timeout * maximum_attempts
        + _llm_retry_backoff_sum(retry_policy)
        + buffer
    )


def _llm_retry_policy_contract_from_json(value: object) -> ManifestLlmRetryPolicy:
    if value is None:
        return ManifestLlmRetryPolicy.default()
    if not isinstance(value, dict):
        return ManifestLlmRetryPolicy.default()
    return ManifestLlmRetryPolicy.from_object(value)


def _llm_retry_backoff_sum(retry_policy: RetryPolicy) -> timedelta:
    maximum_attempts = retry_policy.maximum_attempts or 1
    retry_delays = max(0, maximum_attempts - 1)
    if retry_delays == 0:
        return timedelta(0)

    initial_interval = retry_policy.initial_interval or timedelta(seconds=1)
    maximum_interval = retry_policy.maximum_interval
    coefficient = retry_policy.backoff_coefficient or 1.0

    total = timedelta(0)
    current = initial_interval
    for _ in range(retry_delays):
        delay = current
        if maximum_interval is not None and delay > maximum_interval:
            delay = maximum_interval
        total += delay
        current = current * coefficient
    return total
