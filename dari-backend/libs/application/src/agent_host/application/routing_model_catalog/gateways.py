"""Built-in gateways: marketplaces that serve many owners' models under one key.

A gateway is the other kind of execution provider next to model providers
(``providers.py``). Every gateway exposes OpenAI chat completions at one
endpoint, addresses models by owner-prefixed ids (``openai/gpt-6-astra``), is
BYOK-only, and publishes floating per-model prices on a public models list.
Gateways differ only in branding, endpoints, and the shape of that price list,
so each one subclasses ``Gateway`` and describes its own pricing fields.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from types import MappingProxyType
from typing import ClassVar, TypeGuard

from .types import RouterModelCost, RouterModelCostTier

_MTOK = Decimal(1_000_000)
_CACHED_INPUT_KEY = "input_cache_read"
_CACHE_WRITE_KEY = "input_cache_write"


class Gateway(ABC):
    slug: ClassVar[str]
    label: ClassVar[str]
    base_url: ClassVar[str]
    api: ClassVar[str] = "openai-completions"
    # Public list of ``{"data": [{"id": ..., "pricing": ...}]}`` entries.
    models_url: ClassVar[str]
    # Pricing keys for the input and output rates; every gateway names its
    # cache rates input_cache_read and input_cache_write.
    input_key: ClassVar[str]
    output_key: ClassVar[str]

    @property
    def price_keys(self) -> tuple[str, str, str, str]:
        return (self.input_key, self.output_key, _CACHED_INPUT_KEY, _CACHE_WRITE_KEY)

    def model_price(self, pricing: object) -> RouterModelCost | None:
        """Parse one models-list ``pricing`` object; None when unusable."""
        if not isinstance(pricing, dict):
            return None
        input_rate = _per_mtok(pricing.get(self.input_key))
        output_rate = _per_mtok(pricing.get(self.output_key))
        # Zero base rates can be unpublished placeholders, not free inference.
        if not input_rate or not output_rate:
            return None
        return RouterModelCost(
            input=input_rate,
            output=output_rate,
            cached_input=_per_mtok(pricing.get(_CACHED_INPUT_KEY)),
            cache_write=_per_mtok(pricing.get(_CACHE_WRITE_KEY)),
            tiers=self._context_tiers(pricing),
        )

    def _tier(
        self, input_tokens_above: int, pricing: dict, rates: dict
    ) -> RouterModelCostTier | None:
        """One long-context tier from the rates it states.

        Input and output fall back to the base price. A cache rate the tier
        does not state stays None so the snapshot's own tier rate survives
        the overlay instead of the base rate replacing it.
        """
        input_rate = _per_mtok(_stated(rates, self.input_key, pricing))
        output_rate = _per_mtok(_stated(rates, self.output_key, pricing))
        if not input_rate or not output_rate:
            return None
        return RouterModelCostTier(
            input_tokens_above=input_tokens_above,
            input=input_rate,
            output=output_rate,
            cached_input=_per_mtok(rates.get(_CACHED_INPUT_KEY)),
            cache_write=_per_mtok(rates.get(_CACHE_WRITE_KEY)),
        )

    @abstractmethod
    def _context_tiers(self, pricing: dict) -> tuple[RouterModelCostTier, ...]:
        """Long-context tiers, each applying above its prompt-token threshold."""


class OpenRouter(Gateway):
    slug = "openrouter"
    label = "OpenRouter"
    base_url = "https://openrouter.ai/api/v1"
    models_url = "https://openrouter.ai/api/v1/models"
    input_key = "prompt"
    output_key = "completion"

    def _context_tiers(self, pricing: dict) -> tuple[RouterModelCostTier, ...]:
        # Overrides restate only the rates they change; time-of-day overrides
        # are not context tiers.
        overrides = pricing.get("overrides", [])
        if not isinstance(overrides, list):
            return ()
        tiers = []
        for override in overrides:
            if not isinstance(override, dict):
                continue
            threshold = override.get("min_prompt_tokens")
            if not _is_threshold(threshold):
                continue
            if any(key in override for key in ("utc_days", "utc_start", "utc_end")):
                continue
            tier = self._tier(threshold, pricing, override)
            if tier is not None:
                tiers.append(tier)
        return tuple(tiers)


class VercelAIGateway(Gateway):
    slug = "vercel-ai-gateway"
    label = "Vercel AI Gateway"
    base_url = "https://ai-gateway.vercel.sh/v1"
    models_url = "https://ai-gateway.vercel.sh/v1/models"
    input_key = "input"
    output_key = "output"

    def _context_tiers(self, pricing: dict) -> tuple[RouterModelCostTier, ...]:
        # Each rate lists its own ``{"cost", "min", "max"}`` ranges, and a
        # range covers prompts of at least ``min`` tokens, so it is the tier
        # above ``min - 1``.
        ranged: dict[int, dict[str, object]] = {}
        for key in self.price_keys:
            ranges = pricing.get(f"{key}_tiers", [])
            if not isinstance(ranges, list):
                continue
            for item in ranges:
                if not isinstance(item, dict) or item.get("cost") is None:
                    continue
                start = item.get("min")
                if _is_threshold(start):
                    ranged.setdefault(start - 1, {})[key] = item["cost"]
        tiers = []
        for threshold in sorted(ranged):
            tier = self._tier(threshold, pricing, ranged[threshold])
            if tier is not None:
                tiers.append(tier)
        return tuple(tiers)


GATEWAYS: Mapping[str, Gateway] = MappingProxyType(
    {gateway.slug: gateway for gateway in (OpenRouter(), VercelAIGateway())}
)


def _stated(rates: dict, key: str, pricing: dict) -> object:
    value = rates.get(key)
    return pricing.get(key) if value is None else value


def _is_threshold(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _per_mtok(value: object) -> float | None:
    """Convert a USD-per-token rate to USD per million tokens."""
    if not isinstance(value, str | int | float) or isinstance(value, bool):
        return None
    try:
        rate = Decimal(str(value)) * _MTOK
    except InvalidOperation:
        return None
    if not rate.is_finite() or rate < 0:
        return None
    return float(rate)
