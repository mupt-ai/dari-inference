"""Pricing math for router model costs.

Mirrors ``@mupt-ai/dari-router`` pricing so the Python backfill and the
TypeScript runtime stay in sync.
"""

from __future__ import annotations

import re
from decimal import Decimal

from sqlalchemy import case
from sqlalchemy.sql import ColumnElement

from .types import RouterModelCost


_MTOK = Decimal("1000000")
_OPENAI_MIN_CACHE_TOKENS = 1024


def cached_rate(cost: RouterModelCost) -> Decimal:
    """Per-token cost for cached input tokens (cached_input or fallback)."""
    value = cost.cached_input if cost.cached_input is not None else cost.input
    return Decimal(str(value))


def _cache_write_rate(cost: RouterModelCost) -> Decimal | None:
    value = cost.cache_write if cost.cache_write is not None else 0
    return Decimal(str(value)) if value > 0 else None


def _family_provider(model_id: str, provider: str) -> str:
    """Serving-provider alias mapped to the canonical model owner's family.

    Source of truth for the alias mapping lives in
    ``dari/packages/router/src/model_ids.ts`` (``modelFamilyProvider``); this mirror
    must stay in sync with that function and its parity tests.
    """
    normalized = provider.strip().lower()
    if normalized in ("openai-codex", "amazon-bedrock", "azure"):
        owner = model_id.partition("/")[0].strip().lower()
        if owner in ("openai", "anthropic"):
            return owner
    return normalized


def provider_min_cache_tokens(model_id: str, provider: str) -> int:
    """Provider minimum prompt tokens before cache-write pricing applies.

    Mirrors ``@mupt-ai/dari-router``'s ``providerMinCacheTokens`` so pricing
    logic in both the runtime and the Python backfill stays in sync. The
    execution provider is explicit because canonical model ids carry the
    owner's namespace (``deepseek-ai/…``), not the serving provider. Serving
    aliases keep the canonical model owner's cache minimums.
    """
    normalized = _family_provider(model_id, provider)
    if normalized in ("fireworks", "meta"):
        return 0
    if normalized != "anthropic":
        return _OPENAI_MIN_CACHE_TOKENS
    native = model_id.partition("/")[2].lower()
    native = re.sub(r"(?<=\d)\.(?=\d)", "-", native)
    if any(kw in native for kw in ("opus-4-6", "opus-4-5", "haiku-4-5")):
        return 4096
    if "fable-5" in native or "haiku-5-5" in native:
        return 512
    return _OPENAI_MIN_CACHE_TOKENS


def fresh_rate(
    cost: RouterModelCost, *, model_id: str, provider: str, prompt_tokens: int
) -> Decimal:
    """Per-token cost for fresh (non-cached) prompt tokens.

    Uses the cache-write rate only when the provider minimum is met.
    """
    write = _cache_write_rate(cost)
    if write is not None and prompt_tokens >= provider_min_cache_tokens(
        model_id, provider
    ):
        return write
    return Decimal(str(cost.input))


def benchmark_replay_cost_expression(
    cost: RouterModelCost,
    model_id: str,
    provider: str,
    warm_tokens_expr: ColumnElement[int],
    prompt_tokens_expr: ColumnElement[int],
    output_tokens_expr: ColumnElement[int],
) -> ColumnElement[Decimal]:
    """SQLAlchemy expression for the hypothetical benchmark cost of one turn.

    Composes the per-token rate helpers so SQL CTEs don't duplicate the
    pricing logic. The warm/cold classification (``warm_tokens_expr``) is
    provided by the caller since it depends on conversation replay state.
    """
    write_rate = _cache_write_rate(cost)
    if write_rate is not None:
        fresh_input_rate = case(
            (
                prompt_tokens_expr >= provider_min_cache_tokens(model_id, provider),
                write_rate,
            ),
            else_=Decimal(str(cost.input)),
        )
    else:
        fresh_input_rate = Decimal(str(cost.input))
    base_expression = (
        warm_tokens_expr * cached_rate(cost)
        + (prompt_tokens_expr - warm_tokens_expr) * fresh_input_rate
        + output_tokens_expr * Decimal(str(cost.output))
    ) / _MTOK
    if not cost.tiers:
        return base_expression
    return case(
        *[
            (
                prompt_tokens_expr > tier.input_tokens_above,
                benchmark_replay_cost_expression(
                    RouterModelCost(
                        input=tier.input,
                        output=tier.output,
                        cached_input=tier.cached_input,
                        cache_write=tier.cache_write,
                    ),
                    model_id,
                    provider,
                    warm_tokens_expr,
                    prompt_tokens_expr,
                    output_tokens_expr,
                ),
            )
            for tier in sorted(
                cost.tiers, key=lambda tier: tier.input_tokens_above, reverse=True
            )
        ],
        else_=base_expression,
    )
