from __future__ import annotations

import json

import httpx
import pytest

from agent_host.application import RoutingInternalClient, RoutingProviderKeyChecker


def checker(handler) -> RoutingProviderKeyChecker:
    return RoutingProviderKeyChecker(
        RoutingInternalClient(
            routing_url="https://routing.test/",
            internal_token="internal-token",
            transport=httpx.MockTransport(handler),
        )
    )


@pytest.mark.asyncio
async def test_asks_the_routing_service_and_blocks_only_rejected_keys() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        key = json.loads(request.content)["key"]
        result = {"sk-bad": "rejected", "sk-good": "valid"}.get(key, "unchecked")
        return httpx.Response(200, json={"result": result})

    assert await checker(handler).rejects(provider="openai", key="sk-bad") is True
    assert await checker(handler).rejects(provider="openai", key="sk-good") is False
    assert await checker(handler).rejects(provider="openai", key="sk-other") is False
    assert str(requests[0].url) == "https://routing.test/internal/provider-keys/check"
    assert requests[0].headers["X-Dari-Internal-Token"] == "internal-token"
    assert json.loads(requests[0].content) == {"provider": "openai", "key": "sk-bad"}


@pytest.mark.asyncio
async def test_a_routing_failure_never_blocks_a_key() -> None:
    def unavailable(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": "unavailable"})

    def unreachable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    assert await checker(unavailable).rejects(provider="openai", key="k") is False
    assert await checker(unreachable).rejects(provider="openai", key="k") is False
