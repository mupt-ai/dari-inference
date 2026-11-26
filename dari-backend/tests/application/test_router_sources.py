from __future__ import annotations

import pytest

from agent_host.application import router_sources

_MODELS = ("anthropic/opus", "anthropic/sonnet", "openai/sol")


def test_check_sources_matches_the_gateway_rules() -> None:
    assert router_sources.check_sources(["plan", "reset", "key", "managed"]) == [
        "plan",
        "reset",
        "key",
        "managed",
    ]
    assert router_sources.check_sources([]) == []
    cases = [
        ("plan", "Sources must be a list of plan, reset, key, and managed."),
        (["api"], 'Unknown source "api"; use plan, reset, key, or managed.'),
        (["plan", "plan"], "Source plan is listed twice."),
        (["reset", "plan"], "Source reset must come right after plan."),
        (["plan", "key", "reset"], "Source reset must come right after plan."),
    ]
    for value, message in cases:
        with pytest.raises(ValueError) as error:
            router_sources.check_sources(value)
        assert str(error.value) == message


def test_requested_sources_default_keep_and_round_trip_in_order() -> None:
    sources = router_sources.requested_sources(
        {"openai/sol": ["managed", "plan"]},
        models=[*_MODELS, "custom/mine"],
        custom_models={"custom/mine"},
        current={"anthropic/sonnet": ["key"]},
    )
    # Unlisted: kept, else ["plan"], or ["key"] for a custom model.
    assert sources == {
        "anthropic/opus": ["plan"],
        "anthropic/sonnet": ["key"],
        "openai/sol": ["managed", "plan"],
        "custom/mine": ["key"],
    }
    with pytest.raises(ValueError, match="enabled models"):
        router_sources.requested_sources(
            {"openai/other": ["plan"]}, models=_MODELS, custom_models=set(), current={}
        )
