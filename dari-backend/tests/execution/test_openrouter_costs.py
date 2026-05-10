"""Unit tests for OpenRouter response → cost breakdown extraction."""

from __future__ import annotations

from decimal import Decimal

from agent_host.execution.llm.openrouter import extract_openrouter_cost


def test_extract_returns_none_when_usage_is_missing() -> None:
    assert extract_openrouter_cost({"id": "resp_1"}) is None


def test_extract_returns_none_when_cost_field_is_absent() -> None:
    # Non-OpenRouter providers return usage without a cost field.
    response = {
        "id": "resp_1",
        "usage": {"input_tokens": 5, "output_tokens": 2},
    }
    assert extract_openrouter_cost(response) is None


def test_extract_parses_openai_responses_shape() -> None:
    response = {
        "id": "gen-ABC",
        "model": "anthropic/claude-sonnet-4.6",
        "usage": {
            "input_tokens": 120,
            "output_tokens": 30,
            "input_tokens_details": {"cached_tokens": 40},
            "output_tokens_details": {"reasoning_tokens": 5},
            "cost": "0.00123",
            "cost_details": {
                "prompt_cost": 0.001,
                "completion_cost": 0.00023,
                "cached_prompt_cost": 0.00005,
                "reasoning_cost": 0.0,
            },
        },
    }
    breakdown = extract_openrouter_cost(response)
    assert breakdown is not None
    assert breakdown.provider_request_id == "gen-ABC"
    assert breakdown.model == "anthropic/claude-sonnet-4.6"
    assert breakdown.total_cost_usd == Decimal("0.00123")
    assert breakdown.input_tokens == 120
    assert breakdown.cached_input_tokens == 40
    assert breakdown.reasoning_tokens == 5
    assert breakdown.output_tokens == 30
    assert breakdown.input_cost_usd == Decimal("0.001")
    assert breakdown.output_cost_usd == Decimal("0.00023")
    assert breakdown.cached_input_cost_usd == Decimal("0.00005")
    assert breakdown.reasoning_cost_usd == Decimal("0")


def test_extract_parses_chat_completions_shape() -> None:
    response = {
        "id": "gen-XYZ",
        "model": "openai/gpt-4o-mini",
        "usage": {
            "prompt_tokens": 200,
            "completion_tokens": 50,
            "prompt_tokens_details": {"cached_tokens": 10},
            "cost": 0.002,
        },
    }
    breakdown = extract_openrouter_cost(response)
    assert breakdown is not None
    assert breakdown.total_cost_usd == Decimal("0.002")
    assert breakdown.input_tokens == 200
    assert breakdown.cached_input_tokens == 10
    assert breakdown.output_tokens == 50


def test_extract_uses_upstream_costs_when_flat_cost_details_absent() -> None:
    response = {
        "id": "gen-UPS",
        "model": "openai/gpt-4o",
        "usage": {
            "input_tokens": 10,
            "output_tokens": 5,
            "cost": 0.0012,
            "cost_details": {
                "upstream_inference_prompt_cost": {"usd": 0.0009},
                "upstream_inference_completions_cost": {"usd": 0.0003},
            },
        },
    }
    breakdown = extract_openrouter_cost(response)
    assert breakdown is not None
    assert breakdown.input_cost_usd == Decimal("0.0009")
    assert breakdown.output_cost_usd == Decimal("0.0003")


def test_extract_falls_back_to_model_id_when_response_lacks_it() -> None:
    response = {
        "id": "gen-1",
        "usage": {"input_tokens": 1, "output_tokens": 1, "cost": 0.001},
    }
    breakdown = extract_openrouter_cost(response, model_id="provider/model")
    assert breakdown is not None
    assert breakdown.model == "provider/model"


def test_extract_handles_none_input() -> None:
    assert extract_openrouter_cost(None) is None
