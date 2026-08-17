"""Contracts for platform router templates."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .reasoning_api import ReasoningEffort
from .routing_api import (
    ROUTER_ENABLED_MODELS_MAX_COUNT,
    ROUTER_EVAL_IMPORTS_MAX_COUNT,
    ROUTER_PRIMARY_RETRIES_DEFAULT,
    ROUTER_PRIMARY_RETRIES_MAX,
    ProviderKeySources,
    RouterCustomConfigBody,
    RoutingStrategy,
)


ROUTER_TEMPLATE_DESCRIPTION_MAX_CHARS = 500


class RouterTemplateConfigBody(BaseModel):
    """Credential-free router configuration stored by a template."""

    model_config = ConfigDict(extra="forbid")

    enabled_models: list[str] = Field(
        min_length=1,
        max_length=ROUTER_ENABLED_MODELS_MAX_COUNT,
    )
    model_providers: dict[str, str] | None = None
    eval_ids: list[str] = Field(
        default_factory=list,
        max_length=ROUTER_EVAL_IMPORTS_MAX_COUNT,
    )
    routing_strategy: RoutingStrategy = "slm"
    custom_config: RouterCustomConfigBody | None = None
    model_thinking_levels: dict[str, list[ReasoningEffort]] | None = None
    fast_models: list[str] = Field(default_factory=list)
    speculative_routing: bool = True
    primary_retries: int = Field(
        default=ROUTER_PRIMARY_RETRIES_DEFAULT,
        ge=0,
        le=ROUTER_PRIMARY_RETRIES_MAX,
    )
    model_fallback_enabled: bool = True
    fallback_requires_different_provider: bool = True
    personal_oauth_enabled: bool = True
    personal_oauth_fallback_enabled: bool = True
    eval_score_imputation: bool = False


class RouterTemplateMutationPayload(RouterTemplateConfigBody):
    """Create or fully update one router template."""

    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(
        default=None,
        max_length=ROUTER_TEMPLATE_DESCRIPTION_MAX_CHARS,
    )


class RouterTemplateStoredConfigBody(RouterTemplateConfigBody):
    """Normalized template configuration persisted as JSON."""

    model_providers: dict[str, str]
    provider_key_sources: ProviderKeySources

    @model_validator(mode="before")
    @classmethod
    def add_legacy_native_provider_bindings(cls, value: Any) -> Any:
        """Backfill model_providers for templates persisted before the field existed.

        Legacy rows have no model_providers key, and migration 2d7cd679e9ae
        only binds renamed owner-namespace models, so provider-prefixed
        enabled models that were never renamed stay unbound. Derive a binding
        from each missing enabled model's first path segment so the stored
        map always covers enabled_models.
        """
        if not isinstance(value, dict):
            return value
        enabled_models = value.get("enabled_models")
        if not isinstance(enabled_models, list):
            return value
        existing = value.get("model_providers")
        if not isinstance(existing, dict):
            existing = {}
        derived = {
            model_id: model_id.split("/", 1)[0]
            for model_id in enabled_models
            if isinstance(model_id, str)
            and "/" in model_id
            and model_id not in existing
        }
        model_providers = {**derived, **existing}
        return {**value, "model_providers": model_providers}


class RouterTemplateResponseBody(RouterTemplateStoredConfigBody):
    """One draft or published router template snapshot."""

    id: str
    name: str
    description: str | None
    created_by_user_id: str
    created_at: datetime
    updated_at: datetime
    published_at: datetime | None

    @classmethod
    def from_summary(cls, summary: Any) -> RouterTemplateResponseBody:
        return cls(
            id=summary.id,
            name=summary.name,
            description=summary.description,
            created_by_user_id=summary.created_by_user_id,
            created_at=summary.created_at,
            updated_at=summary.updated_at,
            published_at=summary.published_at,
            **summary.config.model_dump(),
        )


class RouterTemplatesResponseBody(BaseModel):
    """A router-template collection."""

    templates: list[RouterTemplateResponseBody]
