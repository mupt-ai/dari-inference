"""Sentry initialization shared across Dari backend services."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
import logging

import sentry_sdk

logger = logging.getLogger(__name__)


def capture_exception(
    exc: BaseException,
    *,
    operation: str,
    context: Mapping[str, object] | None = None,
) -> str | None:
    """Report a suppressed exception and return its accepted Sentry event ID."""
    with sentry_sdk.new_scope() as scope:
        scope.set_tag("operation", operation)
        if context:
            scope.set_context(operation, dict(context))
        return sentry_sdk.capture_exception(exc)


def init_sentry(
    *,
    dsn: str | None,
    environment: str,
    release: str | None,
    service: str,
    traces_sample_rate: float,
) -> None:
    """Initialize Sentry for the given service. No-op when dsn is empty."""
    if not dsn:
        return
    sentry_sdk.init(
        dsn=dsn,
        environment=environment,
        release=release,
        traces_sample_rate=traces_sample_rate,
        send_default_pii=False,
        include_local_variables=False,
        # Request bodies carry Dari Link tokens, codes, and client secrets.
        max_request_body_size="never",
    )
    sentry_sdk.set_tag("service", service)
    logger.info(
        "sentry.initialized",
        extra={
            "service": service,
            "environment": environment,
            "release": release,
            "traces_sample_rate": traces_sample_rate,
        },
    )


def start_sentry_heartbeat(
    *,
    monitor_slug: str,
    interval_seconds: int = 60,
    schedule_minutes: int = 5,
    margin_minutes: int = 1,
) -> asyncio.Task[None]:
    """Push periodic check-ins to a Sentry cron monitor.

    The inline ``monitor_config`` auto-creates the monitor on first
    check-in, so deploying this is enough — no manual setup in the
    Sentry UI. Caller must cancel the returned task on shutdown.
    """
    monitor_config = {
        "schedule": {
            "type": "interval",
            "value": schedule_minutes,
            "unit": "minute",
        },
        "checkin_margin": margin_minutes,
        "max_runtime": 1,
        "timezone": "UTC",
    }

    async def heartbeat() -> None:
        while True:
            sentry_sdk.crons.capture_checkin(
                monitor_slug=monitor_slug,
                status="ok",
                monitor_config=monitor_config,
            )
            await asyncio.sleep(interval_seconds)

    return asyncio.create_task(heartbeat(), name="sentry_heartbeat")
