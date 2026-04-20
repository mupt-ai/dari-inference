"""Thin PostHog wrapper for product-analytics events.

Capture is fire-and-forget and non-blocking — PostHog batches events on a
background thread. Unconfigured calls are no-ops so emit sites don't need
defensive checks.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

_client: Any | None = None


def init_posthog(
    *,
    api_key: str | None,
    host: str = "https://us.i.posthog.com",
    enabled: bool = True,
) -> None:
    """Initialize the process-wide PostHog client. Idempotent; no-op when disabled."""
    global _client
    if _client is not None:
        return
    if not enabled or not api_key:
        return
    try:
        from posthog import Posthog
    except ImportError:
        logger.warning("telemetry.posthog_import_failed")
        return
    _client = Posthog(project_api_key=api_key, host=host)


def is_enabled() -> bool:
    """Return whether telemetry capture is active."""
    return _client is not None


def capture(
    event: str,
    *,
    distinct_id: str,
    properties: dict[str, Any] | None = None,
) -> None:
    """Emit one product-analytics event. No-op when telemetry is disabled."""
    if _client is None:
        return
    try:
        _client.capture(
            distinct_id=distinct_id,
            event=event,
            properties=properties or {},
        )
    except Exception:
        logger.warning(
            "telemetry.capture_failed",
            extra={"event": event},
            exc_info=True,
        )


def shutdown() -> None:
    """Flush pending events and close the client."""
    global _client
    if _client is None:
        return
    try:
        _client.shutdown()
    except Exception:
        logger.warning("telemetry.shutdown_failed", exc_info=True)
    finally:
        _client = None
