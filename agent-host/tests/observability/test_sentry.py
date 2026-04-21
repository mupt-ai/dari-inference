"""Tests for the shared Sentry initializer."""

from __future__ import annotations

import sentry_sdk

from agent_host.observability import init_sentry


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
