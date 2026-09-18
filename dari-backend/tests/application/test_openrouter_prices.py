"""OpenRouter marketplace price feed."""

from __future__ import annotations

import json

import httpx
import pytest

from agent_host.application.routing_model_catalog.openrouter_prices import (
    OpenRouterPriceFeed,
)


def _models_response(models: list[dict]) -> httpx.Response:
    return httpx.Response(200, text=json.dumps({"data": models}))


def _transport(responses: list[httpx.Response]) -> httpx.MockTransport:
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        response = responses[min(calls["count"], len(responses) - 1)]
        calls["count"] += 1
        return response

    transport = httpx.MockTransport(handler)
    transport.calls = calls  # type: ignore[attr-defined]
    return transport


async def test_prices_convert_per_token_rates_to_per_mtok() -> None:
    transport = _transport(
        [
            _models_response(
                [
                    {
                        "id": "Deepseek/deepseek-v4-pro-0813",
                        "pricing": {
                            "prompt": "0.0000005",
                            "completion": "0.000001",
                            "input_cache_read": "0.00000005",
                            "input_cache_write": "0",
                        },
                    },
                    {
                        "id": "z-ai/glm-5.2",
                        "pricing": {"prompt": "0.0000007", "completion": "0.0000021"},
                    },
                ]
            )
        ]
    )
    feed = OpenRouterPriceFeed(transport=transport)

    prices = await feed.prices()

    pro = prices["deepseek/deepseek-v4-pro-0813"]
    assert pro.input == pytest.approx(0.5)
    assert pro.output == pytest.approx(1.0)
    assert pro.cached_input == pytest.approx(0.05)
    assert pro.cache_write == pytest.approx(0.0)
    glm = prices["z-ai/glm-5.2"]
    assert glm.input == pytest.approx(0.7)
    assert glm.cached_input is None
    assert glm.cache_write is None


async def test_prices_skip_models_without_usable_pricing() -> None:
    transport = _transport(
        [
            _models_response(
                [
                    {"id": "broken/model", "pricing": {"prompt": "not-a-number"}},
                    {
                        "id": "negative/model",
                        "pricing": {"prompt": "-1", "completion": "1"},
                    },
                    {
                        "id": "ok/model",
                        "pricing": {"prompt": "0.000001", "completion": "0.000002"},
                    },
                ]
            )
        ]
    )
    feed = OpenRouterPriceFeed(transport=transport)

    prices = await feed.prices()

    assert set(prices) == {"ok/model"}


async def test_prices_cache_within_refresh_interval() -> None:
    transport = _transport(
        [
            _models_response(
                [{"id": "ok/model", "pricing": {"prompt": "1", "completion": "1"}}]
            )
        ]
    )
    feed = OpenRouterPriceFeed(transport=transport)

    await feed.prices()
    await feed.prices()

    assert transport.calls["count"] == 1  # type: ignore[attr-defined]


async def test_prices_preserve_context_tiers_without_time_overrides() -> None:
    feed = OpenRouterPriceFeed(transport=_transport([_models_response([{
        "id": "openai/test",
        "pricing": {
            "prompt": "0.000004", "completion": "0.000020",
            "input_cache_read": "0.0000004",
            "overrides": [
                {"min_prompt_tokens": 272000, "prompt": "0.000008", "completion": "0.000030", "input_cache_read": "0.0000008"},
                {"utc_days": ["saturday"], "prompt": "0.000001"},
            ],
        },
    }])]))
    price = (await feed.prices())["openai/test"]
    assert len(price.tiers) == 1
    assert price.tiers[0].input_tokens_above == 272000
    assert price.tiers[0].input == 8
    assert price.tiers[0].output == 30
    assert price.tiers[0].cached_input == 0.8


async def test_failed_refresh_serves_last_known_prices() -> None:
    transport = _transport(
        [
            _models_response(
                [{"id": "ok/model", "pricing": {"prompt": "1", "completion": "1"}}]
            ),
            httpx.Response(503),
        ]
    )
    feed = OpenRouterPriceFeed(transport=transport, refresh_seconds=0.0)

    first = await feed.prices()
    second = await feed.prices()

    assert first == second
    assert "ok/model" in second


async def test_unreachable_marketplace_yields_empty_prices() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    feed = OpenRouterPriceFeed(transport=httpx.MockTransport(handler))

    assert await feed.prices() == {}
