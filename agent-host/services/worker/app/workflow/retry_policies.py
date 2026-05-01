"""Retry policies for session workflow activities."""

from __future__ import annotations

from datetime import timedelta

from temporalio.common import RetryPolicy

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
# backed by durable idempotency keys.
SINGLE_ATTEMPT_ACTIVITY_RETRY_POLICY = RetryPolicy(maximum_attempts=1)
