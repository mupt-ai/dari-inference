"""Temporal bootstrap helpers for the API service."""

from __future__ import annotations

from temporalio.client import Client

from agent_host.execution import connect_temporal_client
from app.settings import Settings


def is_temporal_configured(settings: Settings) -> bool:
    """Return whether this API instance should connect to Temporal."""
    return bool(settings.temporal_address and settings.temporal_namespace)


async def create_temporal_client(settings: Settings) -> Client:
    """Create a Temporal client for the configured environment."""
    if not is_temporal_configured(settings):
        raise RuntimeError("Temporal is not configured.")

    return await connect_temporal_client(
        address=settings.temporal_address,
        namespace=settings.temporal_namespace,
        api_key=settings.temporal_api_key,
    )
