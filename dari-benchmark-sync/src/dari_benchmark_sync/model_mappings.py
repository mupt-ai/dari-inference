"""Deploy-versioned public benchmark model mappings."""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from agent_host.application.routing_model_catalog import (
    RouterModelCatalogEntry,
    built_in_router_model_catalog_entries,
)
from agent_host.contracts import REASONING_EFFORT_VALUES
from pydantic import BaseModel, ConfigDict, Field

from .label_matching import normalize_upstream_label
from .types import AliasMapping, PublicBenchmarkAlias

PUBLIC_BENCHMARK_MAPPING_PATHS = {
    source_id: Path(__file__).resolve().parent
    / "benchmarks"
    / source_id
    / "model-mappings.json"
    for source_id in (
        "artificial_analysis",
        "scale_ai",
        "vals_ai",
        "designarena",
        "selfbench",
    )
}

_MappingScope = dict[str, dict[str, str]]
_SourceReportedScope = dict[str, str]


@dataclass(frozen=True, slots=True)
class _LabelClaim:
    model_slug: str
    upstream_label: str


_LabelClaims = dict[str, _LabelClaim]


class _MappingFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    source_wide: _MappingScope = Field(default_factory=dict)
    source_reported: _SourceReportedScope = Field(default_factory=dict)
    eval_scoped: dict[str, _MappingScope] = Field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class PublicBenchmarkMappingIndex:
    """All deploy-versioned mappings grouped for per-benchmark resolution."""

    source_wide: dict[str, _MappingScope]
    eval_scoped: dict[tuple[str, str], _MappingScope]
    source_reported: dict[str, _SourceReportedScope] = field(default_factory=dict)


@lru_cache(maxsize=1)
def load_model_mapping_index() -> PublicBenchmarkMappingIndex:
    """Load and validate every source-owned model mapping file."""
    documents = {
        source_id: _load_mapping_file(source_id, path)
        for source_id, path in PUBLIC_BENCHMARK_MAPPING_PATHS.items()
    }
    index = PublicBenchmarkMappingIndex(
        source_wide={
            source_id: document.source_wide for source_id, document in documents.items()
        },
        eval_scoped={
            (source_id, eval_id): scope
            for source_id, document in documents.items()
            for eval_id, scope in document.eval_scoped.items()
        },
        source_reported={
            source_id: document.source_reported
            for source_id, document in documents.items()
        },
    )
    _validate_mapping_index(index)
    return index


def resolve_model_mapping(
    index: PublicBenchmarkMappingIndex, *, source_id: str, eval_id: str
) -> AliasMapping:
    """Merge source-wide, eval-scoped, and source-reported mappings."""
    merged: dict[str, tuple[PublicBenchmarkAlias, ...]] = {}
    scoped = index.eval_scoped.get((source_id, eval_id), {})
    wide = index.source_wide.get(source_id, {})
    source_reported = index.source_reported.get(source_id, {})
    for slug in sorted(scoped.keys() | wide.keys() | source_reported.keys()):
        labels_by_level = dict(wide.get(slug, {}))
        labels_by_level.update(scoped.get(slug, {}))
        aliases = [
            PublicBenchmarkAlias(upstream_label, thinking_level)
            for thinking_level, upstream_label in sorted(labels_by_level.items())
        ]
        reported_label = source_reported.get(slug)
        static_labels = {
            normalize_upstream_label(source_id, alias.upstream_label)
            for alias in aliases
        }
        if (
            reported_label is not None
            and normalize_upstream_label(source_id, reported_label) not in static_labels
        ):
            aliases.append(
                PublicBenchmarkAlias(
                    upstream_label=reported_label,
                    thinking_level=None,
                )
            )
        merged[slug] = tuple(aliases)
    return merged


def _load_mapping_file(source_id: str, path: Path) -> _MappingFile:
    try:
        return _MappingFile.model_validate_json(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RuntimeError(
            f"Invalid public benchmark mappings for {source_id!r} at {path}: {exc}"
        ) from exc


def _validate_mapping_index(index: PublicBenchmarkMappingIndex) -> None:
    # Imported here because the registry imports source extractors beside this module.
    from dari_benchmark_sync.benchmarks.registry import PUBLIC_BENCHMARK_EVALS

    catalog_models = {
        entry.id: entry for entry in built_in_router_model_catalog_entries()
    }
    source_ids = (
        index.source_wide.keys()
        | index.source_reported.keys()
        | {source_id for source_id, _ in index.eval_scoped}
    )
    for source_id in source_ids:
        scope = index.source_wide.get(source_id, {})
        if source_id == "scale_ai" and scope:
            raise RuntimeError("Scale AI model mappings must be eval-scoped.")
        source_reported = index.source_reported.get(source_id, {})
        if source_id != "vals_ai" and source_reported:
            raise RuntimeError(
                "Source-reported reasoning mappings are only supported for Vals AI."
            )
        source_claims = _validate_scope(
            scope,
            source_id=source_id,
            scope_name="source-wide",
            catalog_models=catalog_models,
        )
        reported_claims = _validate_source_reported_scope(
            source_reported,
            source_id=source_id,
            catalog_models=catalog_models,
        )
        _reject_claim_overlap(
            source_claims,
            reported_claims,
            source_id=source_id,
            left_scope_name="source-wide",
            scope_name="source-reported",
            allow_same_model=True,
        )
        for (scoped_source_id, eval_id), eval_scope in index.eval_scoped.items():
            if scoped_source_id != source_id:
                continue
            config = PUBLIC_BENCHMARK_EVALS.get(eval_id)
            if config is None:
                raise RuntimeError(
                    f"Unknown public benchmark eval {eval_id!r} in {source_id!r} mappings."
                )
            if config.source_id != source_id:
                raise RuntimeError(
                    f"Public benchmark eval {eval_id!r} does not belong to {source_id!r}."
                )
            eval_claims = _validate_scope(
                eval_scope,
                source_id=source_id,
                scope_name=eval_id,
                catalog_models=catalog_models,
            )
            _reject_claim_overlap(
                source_claims,
                eval_claims,
                source_id=source_id,
                left_scope_name="source-wide",
                scope_name=eval_id,
            )
            _reject_claim_overlap(
                reported_claims,
                eval_claims,
                source_id=source_id,
                left_scope_name="source-reported",
                scope_name=eval_id,
                allow_same_model=True,
            )


def _validate_scope(
    scope: _MappingScope,
    *,
    source_id: str,
    scope_name: str,
    catalog_models: dict[str, RouterModelCatalogEntry],
) -> _LabelClaims:
    claimed_labels: _LabelClaims = {}
    for model_slug, labels_by_level in scope.items():
        catalog_model = catalog_models.get(model_slug)
        if catalog_model is None:
            raise RuntimeError(
                f"Model slug {model_slug!r} in {source_id!r} {scope_name!r} "
                "mappings is not in the built-in router model catalog."
            )
        if not labels_by_level:
            raise RuntimeError(
                f"Model slug {model_slug!r} in {source_id!r} {scope_name!r} "
                "mappings has no upstream labels."
            )
        for thinking_level, upstream_label in labels_by_level.items():
            if thinking_level not in REASONING_EFFORT_VALUES:
                raise RuntimeError(
                    f"Unsupported reasoning level {thinking_level!r} for "
                    f"{model_slug!r} in {source_id!r} {scope_name!r} mappings."
                )
            supported_levels = catalog_model.supported_thinking_levels
            if supported_levels is not None and thinking_level not in supported_levels:
                raise RuntimeError(
                    f"Reasoning level {thinking_level!r} is not supported by "
                    f"{model_slug!r} in {source_id!r} {scope_name!r} mappings."
                )
            if not upstream_label.strip():
                raise RuntimeError(
                    f"Blank upstream label for {model_slug!r} at "
                    f"{thinking_level!r} in {source_id!r} {scope_name!r} mappings."
                )
            normalized_label = normalize_upstream_label(source_id, upstream_label)
            existing_claim = claimed_labels.get(normalized_label)
            if existing_claim is not None:
                raise RuntimeError(
                    f"Upstream label {upstream_label!r} conflicts with "
                    f"{existing_claim.upstream_label!r} in {source_id!r} "
                    f"{scope_name!r} mappings."
                )
            claimed_labels[normalized_label] = _LabelClaim(
                model_slug=model_slug,
                upstream_label=upstream_label,
            )
    return claimed_labels


def _validate_source_reported_scope(
    scope: _SourceReportedScope,
    *,
    source_id: str,
    catalog_models: dict[str, RouterModelCatalogEntry],
) -> _LabelClaims:
    claimed_labels: _LabelClaims = {}
    for model_slug, upstream_label in scope.items():
        if model_slug not in catalog_models:
            raise RuntimeError(
                f"Model slug {model_slug!r} in {source_id!r} source-reported "
                "mappings is not in the built-in router model catalog."
            )
        if not upstream_label.strip():
            raise RuntimeError(
                f"Blank source-reported upstream label for {model_slug!r} "
                f"in {source_id!r} mappings."
            )
        normalized_label = normalize_upstream_label(source_id, upstream_label)
        existing_claim = claimed_labels.get(normalized_label)
        if existing_claim is not None:
            raise RuntimeError(
                f"Upstream label {upstream_label!r} conflicts with "
                f"{existing_claim.upstream_label!r} in {source_id!r} "
                "source-reported mappings."
            )
        claimed_labels[normalized_label] = _LabelClaim(
            model_slug=model_slug,
            upstream_label=upstream_label,
        )
    return claimed_labels


def _reject_claim_overlap(
    left: _LabelClaims,
    right: _LabelClaims,
    *,
    source_id: str,
    left_scope_name: str,
    scope_name: str,
    allow_same_model: bool = False,
) -> None:
    overlap = {
        normalized_label
        for normalized_label in left.keys() & right.keys()
        if not (
            allow_same_model
            and left[normalized_label].model_slug == right[normalized_label].model_slug
        )
    }
    if not overlap:
        return
    label = left[min(overlap)].upstream_label
    raise RuntimeError(
        f"Upstream label {label!r} overlaps {left_scope_name} and "
        f"{scope_name!r} mappings for {source_id!r}."
    )
