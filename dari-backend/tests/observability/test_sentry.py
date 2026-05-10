"""Tests for the shared Sentry initializer."""

from __future__ import annotations

import asyncio
from unittest.mock import patch

import pytest
import sentry_sdk

from agent_host.observability import init_sentry, start_sentry_heartbeat


def test_init_sentry_no_dsn_is_noop() -> None:
    """An empty DSN leaves the Sentry client unconfigured."""
    sentry_sdk.get_client().close()
    init_sentry(
        dsn=None,
        environment="test",
        release=None,
        service="api",
        traces_sample_rate=0.1,
    )
    assert not sentry_sdk.is_initialized()


def test_init_sentry_with_dsn_sets_service_tag() -> None:
    """Initializing with a DSN activates the SDK and tags events with service."""
    init_sentry(
        dsn="https://examplePublicKey@o0.ingest.sentry.io/0",
        environment="test",
        release="abc123",
        service="api",
        traces_sample_rate=0.25,
    )
    try:
        assert sentry_sdk.is_initialized()
        scope = sentry_sdk.get_isolation_scope()
        assert scope._tags.get("service") == "api"
    finally:
        sentry_sdk.get_client().close()


@pytest.mark.anyio
async def test_start_sentry_heartbeat_emits_checkins() -> None:
    """The heartbeat task emits a check-in immediately and on each tick."""
    with patch("agent_host.observability.sentry.sentry_sdk.crons") as crons:
        task = start_sentry_heartbeat(
            monitor_slug="session-worker-test",
            interval_seconds=0,
        )
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    assert crons.capture_checkin.call_count >= 2
    kwargs = crons.capture_checkin.call_args.kwargs
    assert kwargs["monitor_slug"] == "session-worker-test"
    assert kwargs["status"] == "ok"
    assert kwargs["monitor_config"]["schedule"]["unit"] == "minute"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"
