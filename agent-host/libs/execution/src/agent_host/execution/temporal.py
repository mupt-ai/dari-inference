"""Temporal client helpers shared across services."""

from __future__ import annotations

import asyncio
import logging

from temporalio.client import Client

logger = logging.getLogger(__name__)

# The Rust Temporal bridge fires DNS lookups immediately at connect time.
# In compose, depends_on:service_healthy fires when Temporal's own internal
# healthcheck passes, but that can precede the point at which Docker's
# embedded DNS has a fresh answer for the `temporal` service name from
# other containers — so the first attempt occasionally fails with EAI_AGAIN.
# A bounded retry covers that window without masking genuine outages.
_MAX_CONNECT_ATTEMPTS = 10
_CONNECT_BACKOFF_SECONDS = 2.0


async def connect_temporal_client(
    *,
    address: str,
    namespace: str,
    api_key: str | None = None,
) -> Client:
    """Connect a Temporal client using the service's configured settings."""
    last_error: Exception | None = None
    for attempt in range(1, _MAX_CONNECT_ATTEMPTS + 1):
        try:
            return await Client.connect(
                address,
                namespace=namespace,
                api_key=api_key or None,
                tls=bool(api_key),
            )
        except RuntimeError as exc:
            last_error = exc
            if attempt >= _MAX_CONNECT_ATTEMPTS:
                break
            logger.warning(
                "temporal_connect_retry attempt=%d/%d address=%s error=%s",
                attempt,
                _MAX_CONNECT_ATTEMPTS,
                address,
                exc,
            )
            await asyncio.sleep(_CONNECT_BACKOFF_SECONDS)
    assert last_error is not None
    raise last_error
