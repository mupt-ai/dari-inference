"""Overlay live gateway prices onto catalog entries.

Gateway mapping costs in gateway-model-mappings.json are snapshots; a
gateway's real prices float with the upstream that serves a request and change
without notice. Serving paths overlay each gateway's current price by native
model id and keep the snapshot when the gateway has no price for a model or is
unreachable.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import time
from collections.abc import Iterable, Mapping
from types import MappingProxyType
from typing import Protocol

import httpx

from .gateways import GATEWAYS, Gateway
from .types import (
    RouterModelCatalogEntry,
    RouterModelCost,
    RouterModelCostTier,
    RouterModelExecutionConfig,
)

logger = logging.getLogger(__name__)

_REFRESH_SECONDS = 900.0
_FETCH_TIMEOUT_SECONDS = 5.0


class GatewayPriceFeed:
    """Cached view of one gateway's public per-model prices.

    ``prices`` serves the last successful fetch while the gateway is
    unreachable, and an empty mapping before the first success so callers fall
    back to their configured snapshot prices. Failed refreshes back off a full
    refresh interval instead of retrying on every call.
    """

    def __init__(
        self,
        gateway: Gateway,
        *,
        refresh_seconds: float = _REFRESH_SECONDS,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._gateway = gateway
        self._refresh_seconds = refresh_seconds
        self._transport = transport
        self._fetched_at: float | None = None
        self._refreshing = False
        self._prices: Mapping[str, RouterModelCost] = MappingProxyType({})

    async def prices(self) -> Mapping[str, RouterModelCost]:
        """Current prices keyed by lowercase gateway model id."""
        if self._fresh() or self._refreshing:
            return self._prices
        # No lock: concurrent callers on a just-expired cache may race into a
        # duplicate fetch, which is harmless at this refresh interval, and a
        # per-event-loop lock would leak across test loops.
        self._refreshing = True
        try:
            fetched = await self._fetch()
        except (httpx.HTTPError, ValueError, asyncio.TimeoutError) as exc:
            logger.warning("%s price refresh failed: %s", self._gateway.label, exc)
            self._fetched_at = time.monotonic()
            return self._prices
        finally:
            self._refreshing = False
        self._fetched_at = time.monotonic()
        self._prices = MappingProxyType(fetched)
        return self._prices

    def _fresh(self) -> bool:
        return (
            self._fetched_at is not None
            and time.monotonic() - self._fetched_at < self._refresh_seconds
        )

    async def _fetch(self) -> dict[str, RouterModelCost]:
        async with httpx.AsyncClient(
            timeout=_FETCH_TIMEOUT_SECONDS, transport=self._transport
        ) as client:
            response = await client.get(self._gateway.models_url)
        response.raise_for_status()
        payload = response.json()
        models = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(models, list):
            raise ValueError(f"{self._gateway.label} models response has no data list.")
        prices: dict[str, RouterModelCost] = {}
        for model in models:
            if not isinstance(model, dict):
                continue
            model_id = model.get("id")
            price = self._gateway.model_price(model.get("pricing"))
            if isinstance(model_id, str) and model_id and price is not None:
                prices[model_id.lower()] = price
        if not prices:
            raise ValueError(
                f"{self._gateway.label} models response contained no usable prices."
            )
        return prices


class _PriceFeed(Protocol):
    async def prices(self) -> Mapping[str, RouterModelCost]: ...


_feeds: Mapping[str, _PriceFeed] = {
    slug: GatewayPriceFeed(gateway) for slug, gateway in GATEWAYS.items()
}


async def entries_with_live_gateway_prices(
    entries: tuple[RouterModelCatalogEntry, ...],
) -> tuple[RouterModelCatalogEntry, ...]:
    prices = await _live_prices(entry.provider for entry in entries)
    if not prices:
        return entries
    return tuple(
        (
            dataclasses.replace(entry, cost=cost)
            if (
                cost := _live_cost(
                    entry.native_model_id, entry.cost, prices.get(entry.provider)
                )
            )
            is not None
            else entry
        )
        for entry in entries
    )


async def configs_with_live_gateway_prices(
    configs: dict[str, RouterModelExecutionConfig],
) -> dict[str, RouterModelExecutionConfig]:
    prices = await _live_prices(config.provider for config in configs.values())
    if not prices:
        return configs
    return {
        model_id: (
            dataclasses.replace(config, cost=cost)
            if (
                cost := _live_cost(
                    config.native_model_id, config.cost, prices.get(config.provider)
                )
            )
            is not None
            else config
        )
        for model_id, config in configs.items()
    }


async def _live_prices(
    providers: Iterable[str],
) -> dict[str, Mapping[str, RouterModelCost]]:
    """Current prices of each gateway among ``providers`` that has any."""
    slugs = sorted(set(providers) & _feeds.keys())
    fetched = await asyncio.gather(*(_feeds[slug].prices() for slug in slugs))
    return {slug: prices for slug, prices in zip(slugs, fetched) if prices}


def _live_cost(
    native_model_id: str | None,
    snapshot: RouterModelCost,
    prices: Mapping[str, RouterModelCost] | None,
) -> RouterModelCost | None:
    if not native_model_id or prices is None:
        return None
    price = prices.get(native_model_id.lower())
    if price is None:
        return None
    # Cache rates override only when the gateway states a positive one.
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
            cached_input=tier.cached_input
            or (snapshot.cached_input if snapshot else None),
            cache_write=tier.cache_write
            or (snapshot.cache_write if snapshot else None),
        )
    return tuple(tiers[threshold] for threshold in sorted(tiers))
