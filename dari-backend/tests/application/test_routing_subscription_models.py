from __future__ import annotations

from agent_host.application.routing import (
    _normalize_subscription_models,
    _subscription_served_models,
)

_MODELS = ("anthropic/opus", "anthropic/sonnet", "openai/sol")
_PROVIDERS = {
    "anthropic/opus": "anthropic",
    "anthropic/sonnet": "anthropic",
    "openai/sol": "openai",
}


def _stored(value, current=None, models=_MODELS, subscription_providers=("anthropic",)):
    return _normalize_subscription_models(
        value,
        models=models,
        model_providers=_PROVIDERS,
        subscription_providers=subscription_providers,
        current=current,
    )


def _served(stored, models=_MODELS, subscription_providers=("anthropic",)):
    return _subscription_served_models(
        stored,
        models=models,
        model_providers=_PROVIDERS,
        subscription_providers=subscription_providers,
    )


def test_the_models_kept_off_the_subscription_are_what_is_stored() -> None:
    # A subset keeps the rest off.
    assert _stored(["anthropic/opus"]) == ("anthropic/sonnet",)
    assert _served(("anthropic/sonnet",)) == ("anthropic/opus",)
    # Every model named, or none chosen: nothing is kept off.
    assert _stored(["anthropic/opus", "anthropic/sonnet"]) is None
    assert _stored(None) is None
    assert _served(None) == ("anthropic/opus", "anthropic/sonnet")
    # An explicit empty list keeps every model off: it is not serve-all.
    assert _stored([]) == ("anthropic/opus", "anthropic/sonnet")
    assert _served(("anthropic/opus", "anthropic/sonnet")) == ()
    # Omitted keeps the choice.
    assert _stored(None, current=("anthropic/sonnet",)) == ("anthropic/sonnet",)


def test_a_model_enabled_later_is_served_and_other_providers_are_untouched() -> None:
    # One provider's mix says nothing about another's: OpenAI stays all-served,
    # so a model enabled on it later is served too.
    both = ("anthropic", "openai")
    stored = _stored(["anthropic/opus", "openai/sol"], subscription_providers=both)
    assert stored == ("anthropic/sonnet",)
    later = (*_MODELS, "openai/terra")
    providers = {**_PROVIDERS, "openai/terra": "openai"}
    assert _subscription_served_models(
        stored, models=later, model_providers=providers, subscription_providers=both
    ) == ("anthropic/opus", "openai/sol", "openai/terra")


def test_no_subscription_provider_models_is_not_a_choice() -> None:
    # With nothing a subscription could serve, an empty list stores nothing.
    assert _stored([], models=("openai/sol",)) is None
