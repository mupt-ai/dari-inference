"""Temporal client helpers shared across services."""

from __future__ import annotations

from temporalio.client import Client


async def connect_temporal_client(
    *,
    address: str,
    namespace: str,
    api_key: str | None = None,
) -> Client:
    """Connect a Temporal client using the service's configured settings."""
    return await Client.connect(
        address,
        namespace=namespace,
        api_key=api_key or None,
        tls=bool(api_key),
    )
