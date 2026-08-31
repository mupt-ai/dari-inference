"""Thin PostHog wrapper for product-analytics events.

Capture is best-effort and synchronous so serverless runtimes do not strand
queued events when request CPU is throttled. Unconfigured calls are no-ops so
emit sites don't need defensive checks.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

logger = logging.getLogger(__name__)

ORGANIZATION_GROUP_TYPE = "organization"

FeatureFlagValue = bool | str

_client: Any | None = None


def init_posthog(
    *,
    api_key: str | None,
    host: str = "https://us.i.posthog.com",
    feature_flags_api_key: str | None = None,
) -> None:
    """Initialize analytics and preload feature flags for local evaluation."""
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
    kwargs: dict[str, Any] = {
        "project_api_key": api_key,
        "host": host,
        "sync_mode": True,
        "timeout": 2,
    }
    if feature_flags_api_key:
        kwargs["personal_api_key"] = feature_flags_api_key
    _client = Posthog(**kwargs)
    if feature_flags_api_key:
        try:
            _client.load_feature_flags()
        except Exception:
            logger.warning(
                "telemetry.posthog_feature_flags_load_failed",
                exc_info=True,
            )


def get_feature_flag(
    key: str,
    distinct_id: str,
    *,
    default: FeatureFlagValue,
    groups: dict[str, str] | None = None,
    person_properties: dict[str, Any] | None = None,
    group_properties: dict[str, Any] | None = None,
) -> FeatureFlagValue:
    """Evaluate a cached PostHog flag locally, falling back to ``default``.

    This never makes a request-time PostHog call. Definitions are loaded at
    startup and refreshed by the SDK's background poller.
    """
    if _client is None or not getattr(_client, "feature_flags", None):
        return default
    try:
        value = _client.get_feature_flag(
            key,
            distinct_id,
            groups=groups or {},
            person_properties=person_properties or {},
            group_properties=group_properties or {},
            only_evaluate_locally=True,
            send_feature_flag_events=False,
        )
    except Exception:
        logger.warning(
            "telemetry.feature_flag_evaluation_failed",
            extra={"feature_flag": key},
            exc_info=True,
        )
        return default
    return value if isinstance(value, (bool, str)) else default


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


async def capture_async(
    event: str,
    *,
    distinct_id: str,
    properties: dict[str, Any] | None = None,
    organization_id: str | None = None,
) -> None:
    """Emit one product-analytics event without blocking the asyncio loop."""
    await asyncio.to_thread(
        capture,
        event,
        distinct_id=distinct_id,
        properties=properties,
        organization_id=organization_id,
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


async def identify_user_async(
    *,
    user_id: str,
    email: str | None = None,
    display_name: str | None = None,
) -> None:
    """Set person properties without blocking the asyncio loop."""
    await asyncio.to_thread(
        identify_user,
        user_id=user_id,
        email=email,
        display_name=display_name,
    )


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


async def group_identify_async(
    *,
    group_type: str,
    group_key: str,
    properties: dict[str, Any] | None = None,
) -> None:
    """Set group properties without blocking the asyncio loop."""
    await asyncio.to_thread(
        group_identify,
        group_type=group_type,
        group_key=group_key,
        properties=properties,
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
