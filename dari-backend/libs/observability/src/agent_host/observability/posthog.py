"""Thin PostHog wrapper for product-analytics events.

Capture is fire-and-forget and non-blocking — PostHog batches events on a
background thread. Unconfigured calls are no-ops so emit sites don't need
defensive checks.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

ORGANIZATION_GROUP_TYPE = "organization"

_client: Any | None = None


def init_posthog(
    *,
    api_key: str | None,
    host: str = "https://us.i.posthog.com",
) -> None:
    """Initialize the process-wide PostHog client. No-op when api_key is unset."""
    global _client
    if _client is not None:
        return
    if not api_key:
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
    organization_id: str | None = None,
) -> None:
    """Emit one product-analytics event. No-op when telemetry is disabled.

    When organization_id is set, the event is grouped under the organization
    group type so PostHog group analytics reflect org-level activity.
    """
    if _client is None:
        return
    try:
        merged_properties = dict(properties or {})
        groups: dict[str, str] | None = None
        if organization_id:
            merged_properties["organization_id"] = organization_id
            groups = {ORGANIZATION_GROUP_TYPE: organization_id}
        _client.capture(
            distinct_id=distinct_id,
            event=event,
            properties=merged_properties,
            groups=groups,
        )
    except Exception:
        logger.warning(
            "telemetry.capture_failed",
            extra={"event": event},
            exc_info=True,
        )


def identify_user(
    *,
    user_id: str,
    email: str | None = None,
    display_name: str | None = None,
) -> None:
    """Set person properties (email, name) on a user in PostHog."""
    if _client is None:
        return
    properties: dict[str, Any] = {}
    if email is not None:
        properties["email"] = email
    if display_name is not None:
        properties["name"] = display_name
    if not properties:
        return
    # posthog-python 5.x replaced Client.identify() with Client.set(); emits a
    # $set event that attaches these properties to the person record.
    try:
        _client.set(
            distinct_id=user_id,
            properties=properties,
        )
    except Exception:
        logger.warning("telemetry.identify_failed", exc_info=True)


def group_identify(
    *,
    group_type: str,
    group_key: str,
    properties: dict[str, Any] | None = None,
) -> None:
    """Set properties on a PostHog group (e.g. organization)."""
    if _client is None:
        return
    try:
        _client.group_identify(
            group_type=group_type,
            group_key=group_key,
            properties=properties or {},
        )
    except Exception:
        logger.warning("telemetry.group_identify_failed", exc_info=True)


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
