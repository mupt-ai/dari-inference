"""Check provider API keys through the routing service before saving them."""

from __future__ import annotations

import logging

import httpx

logger = logging.getLogger(__name__)

_CHECK_TIMEOUT_SECONDS = 15.0


class RoutingProviderKeyChecker:
    """Ask the routing service, which owns the per-provider checks, about a key.

    Only a definite rejection from the provider blocks a save. An outage of the
    routing service or the provider is logged and lets the key through, so it
    can never stop anyone from saving a key. Saving a key without the routing
    service configured fails, like every other internal routing call.
    """

    def __init__(
        self,
        *,
        routing_url: str | None,
        internal_token: str | None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._routing_url = routing_url
        self._internal_token = internal_token
        self._transport = transport

    async def rejects(self, *, provider: str, key: str) -> bool:
        if self._routing_url is None or self._internal_token is None:
            raise RuntimeError(
                "DARI_ROUTING_URL and DARI_ROUTING_INTERNAL_TOKEN are required to "
                "check provider API keys before saving them."
            )
        url = f"{self._routing_url.rstrip('/')}/internal/provider-keys/check"
        try:
            async with httpx.AsyncClient(
                timeout=_CHECK_TIMEOUT_SECONDS, transport=self._transport
            ) as client:
                response = await client.post(
                    url,
                    json={"provider": provider, "key": key},
                    headers={"X-Dari-Internal-Token": self._internal_token},
                )
            response.raise_for_status()
            result = response.json().get("result")
        except (httpx.HTTPError, ValueError, AttributeError) as exc:
            logger.warning("Provider key check for %s failed: %s", provider, exc)
            return False
        return result == "rejected"
