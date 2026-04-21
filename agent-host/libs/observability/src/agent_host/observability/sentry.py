"""Sentry initialization shared across Agent Host services."""

from __future__ import annotations

import logging

import sentry_sdk

logger = logging.getLogger(__name__)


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
