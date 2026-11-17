"""The routing service's internal routes, which own the rules the control
plane asks about: provider key checks and Dari Link app credentials."""

from __future__ import annotations

from typing import Any

import httpx


class RoutingInternalClient:
    """Calls the routing service's internal routes with the shared token.

    A call without the routing service configured fails, as every internal
    routing call does.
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

    async def post(
        self, path: str, body: dict[str, Any], *, timeout: float, purpose: str
    ) -> httpx.Response:
        """POST ``body`` to the internal route; ``purpose`` names the call in the
        error when the routing service is not configured."""
        if self._routing_url is None or self._internal_token is None:
            raise RuntimeError(
                f"DARI_ROUTING_URL and DARI_ROUTING_INTERNAL_TOKEN are required to {purpose}."
            )
        async with httpx.AsyncClient(
            timeout=timeout, transport=self._transport
        ) as client:
            return await client.post(
                f"{self._routing_url.rstrip('/')}{path}",
                json=body,
                headers={"X-Dari-Internal-Token": self._internal_token},
            )
