"""Grouping of router model catalog entries by provider."""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from .providers import provider_label
from .types import RouterModelCatalogEntry, RouterModelCatalogGroup


def groups_from_entries(
    entries: Iterable[RouterModelCatalogEntry],
) -> tuple[RouterModelCatalogGroup, ...]:
    grouped: dict[str, list[RouterModelCatalogEntry]] = {}
    for entry in entries:
        grouped.setdefault(entry.provider, []).append(entry)
    return tuple(
        RouterModelCatalogGroup(
            provider=provider,
            provider_label=_provider_label_for_entries(provider, models),
            models=tuple(models),
            supports_managed_key=any(model.supports_managed_key for model in models),
            custom=all(model.custom for model in models),
        )
        for provider, models in grouped.items()
    )


def _provider_label_for_entries(
    provider: str, models: Sequence[RouterModelCatalogEntry]
) -> str:
    for model in models:
        if model.provider_label:
            return model.provider_label
    return provider_label(provider)
