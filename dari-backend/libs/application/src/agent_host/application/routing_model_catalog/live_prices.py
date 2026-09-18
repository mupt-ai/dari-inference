"""Overlay live OpenRouter marketplace prices onto catalog entries.

OpenRouter mapping costs in provider-model-mappings.json are snapshots; the
marketplace's real prices float per serving host. Serving paths overlay the
current marketplace price by native model id and keep the snapshot when the
marketplace has no price for a model or is unreachable.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from typing import Protocol

from .openrouter_prices import OpenRouterModelPrice, OpenRouterPriceFeed
from .types import RouterModelCatalogEntry, RouterModelCost, RouterModelCostTier, RouterModelExecutionConfig

OPENROUTER_PROVIDER = "openrouter"


class _PriceFeed(Protocol):
    async def prices(self) -> Mapping[str, OpenRouterModelPrice]: ...


_feed: _PriceFeed = OpenRouterPriceFeed()


async def entries_with_live_openrouter_prices(
    entries: tuple[RouterModelCatalogEntry, ...],
) -> tuple[RouterModelCatalogEntry, ...]:
    if not any(entry.provider == OPENROUTER_PROVIDER for entry in entries):
        return entries
    prices = await _feed.prices()
    if not prices:
        return entries
    return tuple(
        (
            dataclasses.replace(entry, cost=cost)
            if (
                cost := _live_cost(
                    entry.provider, entry.native_model_id, entry.cost, prices
                )
            )
            is not None
            else entry
        )
        for entry in entries
    )


async def configs_with_live_openrouter_prices(
    configs: dict[str, RouterModelExecutionConfig],
) -> dict[str, RouterModelExecutionConfig]:
    if not any(config.provider == OPENROUTER_PROVIDER for config in configs.values()):
        return configs
    prices = await _feed.prices()
    if not prices:
        return configs
    return {
        model_id: (
            dataclasses.replace(config, cost=cost)
            if (
                cost := _live_cost(
                    config.provider, config.native_model_id, config.cost, prices
                )
            )
            is not None
            else config
        )
        for model_id, config in configs.items()
    }


def _live_cost(
    provider: str,
    native_model_id: str | None,
    snapshot: RouterModelCost,
    prices: Mapping[str, OpenRouterModelPrice],
) -> RouterModelCost | None:
    if provider != OPENROUTER_PROVIDER or not native_model_id:
        return None
    price = prices.get(native_model_id.lower())
    if price is None:
        return None
    # Cache rates override only when the marketplace states a positive one.
    # OpenRouter reports "0" for models it does not cache-price rather than
    # omitting the field, and zero would turn a positive snapshot rate (an
    # Anthropic write premium, say) into "free"; the snapshot already encodes
    # the bill-at-input-vs-free decision for those models.
    return dataclasses.replace(
        snapshot,
        input=price.input,
        output=price.output,
        cached_input=(
            price.cached_input if price.cached_input else snapshot.cached_input
        ),
        cache_write=(price.cache_write if price.cache_write else snapshot.cache_write),
        tiers=_overlay_tiers(snapshot.tiers, price.tiers),
    )


def _overlay_tiers(
    snapshots: tuple[RouterModelCostTier, ...],
    live: tuple[RouterModelCostTier, ...],
) -> tuple[RouterModelCostTier, ...]:
    tiers = {tier.input_tokens_above: tier for tier in snapshots}
    for tier in live:
        snapshot = tiers.get(tier.input_tokens_above)
        tiers[tier.input_tokens_above] = dataclasses.replace(
            tier,
            cached_input=tier.cached_input or (snapshot.cached_input if snapshot else None),
            cache_write=tier.cache_write or (snapshot.cache_write if snapshot else None),
        )
    return tuple(tiers[threshold] for threshold in sorted(tiers))
