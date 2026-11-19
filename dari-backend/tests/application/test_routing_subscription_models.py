from __future__ import annotations

from agent_host.application.routing import _normalize_subscription_models

_MODELS = ("anthropic/opus", "anthropic/sonnet", "openai/sol")
_PROVIDERS = {
    "anthropic/opus": "anthropic",
    "anthropic/sonnet": "anthropic",
    "openai/sol": "openai",
}


def _normalize(value, current=None):
    return _normalize_subscription_models(
        value,
        models=_MODELS,
        model_providers=_PROVIDERS,
        subscription_providers=("anthropic",),
        current=current,
    )


def test_a_subset_is_stored_and_the_full_list_means_all() -> None:
    assert _normalize(["anthropic/opus"]) == ("anthropic/opus",)
    # Naming every model of the subscription's providers goes back to serving
    # all of them, the ones enabled later included.
    assert _normalize(["anthropic/opus", "anthropic/sonnet"], current=("anthropic/opus",)) is None
    # None are served by an empty list, and an omitted one keeps the choice.
    assert _normalize([]) == ()
    assert _normalize(None, current=("anthropic/opus",)) == ("anthropic/opus",)
    assert _normalize(None) is None
