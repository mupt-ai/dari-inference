"""Live OpenRouter marketplace pricing.

OpenRouter is a floating marketplace: the effective price depends on which
upstream host serves a request and changes without notice, so a deploy-
versioned snapshot cannot stay accurate. This module serves the marketplace's
current per-model prices with a short-lived cache; callers overlay them onto
openrouter catalog entries and keep their configured snapshot as the explicit
fallback while the marketplace is unreachable.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from types import MappingProxyType
from .types import RouterModelCostTier

import httpx

logger = logging.getLogger(__name__)

OPENROUTER_MODELS_URL = "https://openrouter.ai/api/v1/models"
_REFRESH_SECONDS = 900.0
_FETCH_TIMEOUT_SECONDS = 5.0
_MTOK = Decimal(1_000_000)


@dataclass(frozen=True, slots=True)
class OpenRouterModelPrice:
    """Marketplace price for one OpenRouter model, in USD per million tokens."""

    input: float
    output: float
    cached_input: float | None
    cache_write: float | None
    tiers: tuple[RouterModelCostTier, ...] = ()


class OpenRouterPriceFeed:
    """Cached view of OpenRouter's public per-model prices.

    ``prices`` serves the last successful fetch while the marketplace is
    unreachable, and an empty mapping before the first success so callers fall
    back to their configured snapshot prices. Failed refreshes back off a full
    refresh interval instead of retrying on every call.
    """

    def __init__(
        self,
        *,
        models_url: str = OPENROUTER_MODELS_URL,
        refresh_seconds: float = _REFRESH_SECONDS,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._models_url = models_url
        self._refresh_seconds = refresh_seconds
        self._transport = transport
        self._fetched_at: float | None = None
        self._refreshing = False
        self._prices: Mapping[str, OpenRouterModelPrice] = MappingProxyType({})

    async def prices(self) -> Mapping[str, OpenRouterModelPrice]:
        """Current prices keyed by lowercase OpenRouter model id."""
        if self._fresh() or self._refreshing:
            return self._prices
        # No lock: concurrent callers on a just-expired cache may race into a
        # duplicate fetch, which is harmless at this refresh interval, and a
        # per-event-loop lock would leak across test loops.
        self._refreshing = True
        try:
            fetched = await self._fetch()
        except (httpx.HTTPError, ValueError, asyncio.TimeoutError) as exc:
            logger.warning("OpenRouter price refresh failed: %s", exc)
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

    async def _fetch(self) -> dict[str, OpenRouterModelPrice]:
        async with httpx.AsyncClient(
            timeout=_FETCH_TIMEOUT_SECONDS, transport=self._transport
        ) as client:
            response = await client.get(self._models_url)
        response.raise_for_status()
        payload = response.json()
        models = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(models, list):
            raise ValueError("OpenRouter models response has no data list.")
        prices: dict[str, OpenRouterModelPrice] = {}
        for model in models:
            if not isinstance(model, dict):
                continue
            model_id = model.get("id")
            price = _model_price(model.get("pricing"))
            if isinstance(model_id, str) and model_id and price is not None:
                prices[model_id.lower()] = price
        if not prices:
            raise ValueError("OpenRouter models response contained no usable prices.")
        return prices


def _model_price(pricing: object) -> OpenRouterModelPrice | None:
    if not isinstance(pricing, dict):
        return None
    input_rate = _per_mtok(pricing.get("prompt"))
    output_rate = _per_mtok(pricing.get("completion"))
    if input_rate is None or output_rate is None:
        return None
    return OpenRouterModelPrice(
        input=input_rate,
        output=output_rate,
        cached_input=_per_mtok(pricing.get("input_cache_read")),
        cache_write=_per_mtok(pricing.get("input_cache_write")),
        tiers=_context_tiers(pricing),
    )


def _context_tiers(pricing: dict) -> tuple[RouterModelCostTier, ...]:
    tiers = []
    overrides = pricing.get("overrides", [])
    if not isinstance(overrides, list):
        return ()
    for override in overrides:
        if not isinstance(override, dict):
            continue
        threshold = override.get("min_prompt_tokens")
        if (
            not isinstance(threshold, int)
            or isinstance(threshold, bool)
            or threshold <= 0
        ):
            continue
        if any(key in override for key in ("utc_days", "utc_start", "utc_end")):
            continue
        merged = {**pricing, **override}
        input_rate = _per_mtok(merged.get("prompt"))
        output_rate = _per_mtok(merged.get("completion"))
        if input_rate is None or output_rate is None:
            continue
        tiers.append(
            RouterModelCostTier(
                input_tokens_above=threshold,
                input=input_rate,
                output=output_rate,
                cached_input=_per_mtok(merged.get("input_cache_read")),
                cache_write=_per_mtok(merged.get("input_cache_write")),
            )
        )
    return tuple(tiers)


def _per_mtok(value: object) -> float | None:
    """Convert OpenRouter's USD-per-token rate to USD per million tokens."""
    if not isinstance(value, str | int | float) or isinstance(value, bool):
        return None
    try:
        rate = Decimal(str(value)) * _MTOK
    except InvalidOperation:
        return None
    if not rate.is_finite() or rate < 0:
        return None
    return float(rate)
