"""Unit tests for benchmark replay pricing helpers in routing_model_catalog."""

from __future__ import annotations

from decimal import Decimal

from agent_host.application.routing_model_catalog import (
    RouterModelCost,
    cached_rate,
    fresh_rate,
    provider_min_cache_tokens,
)


def test_cached_rate_respects_cached_input_field():
    cost = RouterModelCost(input=15, output=75, cached_input=1.5, cache_write=18.75)
    assert cached_rate(cost) == Decimal("1.5")


def test_cached_rate_falls_back_to_input():
    no_cached = RouterModelCost(input=3, output=15)
    assert cached_rate(no_cached) == Decimal("3")


def test_fresh_rate_below_provider_minimum_uses_input():
    # Opus-4 has default Anthropic min of 4096. A 500-token prompt below
    # the threshold bills at the input rate, not cache-write.
    cost = RouterModelCost(input=15, output=75, cached_input=1.5, cache_write=18.75)
    assert fresh_rate(cost, model_id="anthropic/claude-opus-4-6", prompt_tokens=500) == Decimal(
        str(cost.input)
    )


def test_fresh_rate_at_or_above_provider_minimum_uses_cache_write():
    cost = RouterModelCost(input=15, output=75, cached_input=1.5, cache_write=18.75)
    assert fresh_rate(cost, model_id="anthropic/claude-opus-4-6", prompt_tokens=4096) == Decimal(
        str(cost.cache_write)
    )


def test_fresh_rate_falls_back_to_input_when_cache_write_is_zero():
    cost = RouterModelCost(input=0.4, output=1.6, cached_input=0.1, cache_write=0)
    assert fresh_rate(
        cost, model_id="openai/gpt-4.1-mini", prompt_tokens=100_000
    ) == Decimal("0.4")


def test_fresh_rate_falls_back_to_input_when_cache_write_is_none():
    no_write = RouterModelCost(input=3, output=15, cached_input=0.3)
    assert fresh_rate(
        no_write, model_id="openai/gpt-4.1-mini", prompt_tokens=100_000
    ) == Decimal("3")


def test_provider_min_cache_tokens_fireworks_is_zero():
    assert provider_min_cache_tokens("fireworks/llama-v4-preview") == 0


def test_provider_min_cache_tokens_meta_is_zero():
    assert provider_min_cache_tokens("meta/muse-spark-1.1") == 0


def test_provider_min_cache_tokens_openai_default_is_1024():
    assert provider_min_cache_tokens("openai/gpt-4.1-mini") == 1024


def test_provider_min_cache_tokens_unknown_provider_default_is_1024():
    assert provider_min_cache_tokens("custom/my-model") == 1024


def test_provider_min_cache_tokens_anthropic_unknown_is_1024():
    assert provider_min_cache_tokens("anthropic/claude-future-model") == 1024


def test_provider_min_cache_tokens_anthropic_opus_4_is_4096():
    assert provider_min_cache_tokens("anthropic/claude-opus-4-6") == 4096


def test_provider_min_cache_tokens_anthropic_haiku_4_5_is_4096():
    assert provider_min_cache_tokens("anthropic/claude-haiku-4-5") == 4096


def test_provider_min_cache_tokens_anthropic_fable_5_is_512():
    assert provider_min_cache_tokens("anthropic/claude-fable-5") == 512
