"""Live gateway price overlay on catalog serving paths."""

from __future__ import annotations

import pytest
from dataclasses import replace

from agent_host.application.routing_model_catalog import gateway_prices
from agent_host.application.routing_model_catalog.gateway_prices import (
    configs_with_live_gateway_prices,
    entries_with_live_gateway_prices,
)
from agent_host.application.routing_model_catalog.types import (
    RouterModelCatalogEntry,
    RouterModelCost,
    RouterModelCostTier,
    RouterModelExecutionConfig,
)


class _StaticFeed:
    def __init__(self, prices: dict[str, RouterModelCost]) -> None:
        self._prices = prices

    async def prices(self) -> dict[str, RouterModelCost]:
        return self._prices


def _install_openrouter_feed(
    monkeypatch: pytest.MonkeyPatch, prices: dict[str, RouterModelCost]
) -> None:
    monkeypatch.setattr(gateway_prices, "_feeds", {"openrouter": _StaticFeed(prices)})


def _entry(provider: str, native_model_id: str | None) -> RouterModelCatalogEntry:
    return RouterModelCatalogEntry(
        id="zai-org/GLM-5.2",
        provider=provider,
        native_model_id=native_model_id,
        display_name="GLM 5.2",
        cost=RouterModelCost(input=1.4, output=4.4, cached_input=0.14),
    )


def _config(provider: str) -> RouterModelExecutionConfig:
    return RouterModelExecutionConfig(
        provider=provider,
        native_model_id="z-ai/glm-5.2",
        api="openai-completions",
        base_url="https://openrouter.ai/api/v1",
        context_window=128_000,
        max_output_tokens=None,
        cost=RouterModelCost(input=1.4, output=4.4, cached_input=0.14),
        supported_thinking_levels=("off",),
        average_output_tokens={"off": 100},
        default_thinking_level="off",
        thinking_level_aliases=None,
        supports_managed_key=False,
        credential_id=None,
        supports_fast_mode=False,
        fast_mode_cost=None,
    )


@pytest.fixture()
def live_glm_feed(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_openrouter_feed(
        monkeypatch,
        {
            "z-ai/glm-5.2": RouterModelCost(
                input=0.7, output=2.2, cached_input=0.13, cache_write=None
            )
        },
    )


async def test_openrouter_entries_get_marketplace_prices(live_glm_feed: None) -> None:
    entries = (_entry("openrouter", "z-ai/GLM-5.2"),)

    (updated,) = await entries_with_live_gateway_prices(entries)

    assert updated.cost.input == pytest.approx(0.7)
    assert updated.cost.output == pytest.approx(2.2)
    assert updated.cost.cached_input == pytest.approx(0.13)
    # Marketplace publishes no cache-write rate; the snapshot decision holds.
    assert updated.cost.cache_write == entries[0].cost.cache_write


async def test_model_provider_entries_keep_snapshot_prices(live_glm_feed: None) -> None:
    entries = (_entry("fireworks", "accounts/fireworks/models/glm-5p2"),)

    assert await entries_with_live_gateway_prices(entries) == entries


async def test_unknown_marketplace_model_keeps_snapshot(live_glm_feed: None) -> None:
    entries = (_entry("openrouter", "z-ai/unlisted-model"),)

    (updated,) = await entries_with_live_gateway_prices(entries)

    assert updated.cost == entries[0].cost


async def test_execution_configs_get_marketplace_prices(live_glm_feed: None) -> None:
    configs = {"zai-org/GLM-5.2": _config("openrouter")}

    updated = await configs_with_live_gateway_prices(configs)

    assert updated["zai-org/GLM-5.2"].cost.input == pytest.approx(0.7)


async def test_empty_feed_serves_snapshots(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_openrouter_feed(monkeypatch, {})
    configs = {"zai-org/GLM-5.2": _config("openrouter")}

    assert await configs_with_live_gateway_prices(configs) == configs


async def test_zero_marketplace_cache_rates_keep_snapshot_pricing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # OpenRouter reports "0" for cache fields it does not price rather than
    # omitting them; a positive snapshot rate must not become free.
    _install_openrouter_feed(
        monkeypatch,
        {
            "z-ai/glm-5.2": RouterModelCost(
                input=0.7, output=2.2, cached_input=0.0, cache_write=0.0
            )
        },
    )
    entries = (_entry("openrouter", "z-ai/glm-5.2"),)

    (updated,) = await entries_with_live_gateway_prices(entries)

    assert updated.cost.input == pytest.approx(0.7)
    assert updated.cost.cached_input == entries[0].cost.cached_input
    assert updated.cost.cache_write == entries[0].cost.cache_write


@pytest.mark.parametrize("cache_rate", [None, 0.0])
async def test_context_overlay_preserves_snapshot_cache_rates_and_limit(
    monkeypatch, cache_rate
):
    snapshot = RouterModelCostTier(272000, 8, 30, 0.8, 10)
    later = RouterModelCostTier(500000, 12, 40, 1.2, 15)
    cost = RouterModelCost(4, 20, 0.4, 5, tiers=(snapshot, later))
    entry = replace(
        _entry("openrouter", "z-ai/glm-5.2"), cost=cost, standard_context_limit=272000
    )
    config = replace(_config("openrouter"), cost=cost, standard_context_limit=272000)
    _install_openrouter_feed(
        monkeypatch,
        {
            "z-ai/glm-5.2": RouterModelCost(
                3,
                15,
                cache_rate,
                cache_rate,
                tiers=(
                    RouterModelCostTier(272000, 6, 25, cache_rate, cache_rate),
                    RouterModelCostTier(700000, 14, 50, cache_rate, cache_rate),
                ),
            ),
        },
    )
    (updated,) = await entries_with_live_gateway_prices((entry,))
    resolved = (await configs_with_live_gateway_prices({"test": config}))["test"]
    assert updated.standard_context_limit == resolved.standard_context_limit == 272000
    assert updated.cost == resolved.cost
    assert updated.cost.tiers[0] == RouterModelCostTier(272000, 6, 25, 0.8, 10)
    assert updated.cost.tiers[1] == later
    assert updated.cost.tiers[2].cached_input is None
    assert updated.cost.tiers[2].cache_write is None


async def test_each_gateway_overlays_only_its_own_prices(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Gateways name the same model differently and price it independently.
    monkeypatch.setattr(
        gateway_prices,
        "_feeds",
        {
            "openrouter": _StaticFeed(
                {"z-ai/glm-5.2": RouterModelCost(0.7, 2.2, None, None)}
            ),
            "vercel-ai-gateway": _StaticFeed(
                {"zai/glm-5.2": RouterModelCost(0.8, 2.55, None, None)}
            ),
        },
    )
    entries = (
        _entry("openrouter", "z-ai/glm-5.2"),
        _entry("vercel-ai-gateway", "zai/glm-5.2"),
        _entry("vercel-ai-gateway", "z-ai/glm-5.2"),
    )

    openrouter, vercel, misnamed = await entries_with_live_gateway_prices(entries)

    assert openrouter.cost.input == pytest.approx(0.7)
    assert vercel.cost.input == pytest.approx(0.8)
    assert misnamed.cost == entries[2].cost
