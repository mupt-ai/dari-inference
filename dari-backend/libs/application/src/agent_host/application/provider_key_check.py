"""Check provider API keys through the routing service before saving them."""

from __future__ import annotations

import logging

import httpx

from agent_host.application.routing_internal import RoutingInternalClient

logger = logging.getLogger(__name__)

_CHECK_TIMEOUT_SECONDS = 15.0


class RoutingProviderKeyChecker:
    """Ask the routing service, which owns the per-provider checks, about a key.

    Only a definite rejection from the provider blocks a save. An outage of the
    routing service or the provider is logged and lets the key through, so it
    can never stop anyone from saving a key. Saving a key without the routing
    service configured fails, like every other internal routing call.
    """

    def __init__(self, routing: RoutingInternalClient) -> None:
        self._routing = routing

    async def rejects(self, *, provider: str, key: str) -> bool:
        try:
            response = await self._routing.post(
                "/internal/provider-keys/check",
                {"provider": provider, "key": key},
                timeout=_CHECK_TIMEOUT_SECONDS,
                purpose="check provider API keys before saving them",
            )
            response.raise_for_status()
            result = response.json().get("result")
        except (httpx.HTTPError, ValueError, AttributeError) as exc:
            logger.warning("Provider key check for %s failed: %s", provider, exc)
            return False
        return result == "rejected"
