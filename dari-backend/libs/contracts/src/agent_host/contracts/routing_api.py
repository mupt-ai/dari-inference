"""Contracts for org-scoped Dari routers."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .evals_api import EvalSourceKind, EvalVisibility


ProviderKeySource = Literal["user", "managed"]
ProviderKeys = dict[str, str]
ProviderKeySources = dict[str, ProviderKeySource]
ROUTER_EVAL_IMPORTS_MAX_COUNT = 10


class CreateRouterPayload(BaseModel):
    """Create one model router."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    enabled_models: list[str] = Field(min_length=1)
    provider_keys: ProviderKeys = Field(default_factory=dict)
    provider_key_sources: ProviderKeySources | None = None
    eval_ids: list[str] = Field(
        default_factory=list,
        max_length=ROUTER_EVAL_IMPORTS_MAX_COUNT,
    )


class UpdateRouterPayload(BaseModel):
    """Update one model router."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    enabled_models: list[str] = Field(min_length=1)
    provider_keys: ProviderKeys = Field(default_factory=dict)
    provider_key_sources: ProviderKeySources | None = None
    eval_ids: list[str] | None = Field(
        default=None,
        max_length=ROUTER_EVAL_IMPORTS_MAX_COUNT,
    )


class RouterEvalSummaryResponseBody(BaseModel):
    """One eval scorecard imported into a router response."""

    id: str
    name: str
    description: str | None
    metric_name: str
    metric_unit: str | None
    higher_is_better: bool
    visibility: EvalVisibility
    source_kind: EvalSourceKind
    row_count: int


class RouterResponseBody(BaseModel):
    """Public summary for one model router."""

    id: str
    name: str
    enabled_models: list[str]
    providers: list[str]
    provider_key_sources: ProviderKeySources
    evals: list[RouterEvalSummaryResponseBody]
    created_by_user_id: str
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None


class RoutersResponseBody(BaseModel):
    """List of model routers for one organization."""

    routers: list[RouterResponseBody]


class ResolveRouterPayload(BaseModel):
    """Internal request to resolve a router for external or agent-runtime use."""

    model_config = ConfigDict(extra="forbid")

    api_key: str | None = None
    organization_id: str | None = None


class ResolveRouterEvalScoreBody(BaseModel):
    """One imported eval score row visible to the routing runtime."""

    model_id: str
    score: float
    notes: str | None


class ResolveRouterEvalBody(BaseModel):
    """One imported eval scorecard visible to the routing runtime."""

    id: str
    name: str
    description: str | None
    metric_name: str
    metric_unit: str | None
    higher_is_better: bool
    source_kind: EvalSourceKind
    scores: list[ResolveRouterEvalScoreBody]


class ResolveRouterResponseBody(BaseModel):
    """Internal response containing router config and decrypted provider keys."""

    organization_id: str
    enabled_models: list[str]
    provider_keys: ProviderKeys
    provider_key_sources: ProviderKeySources
    evals: list[ResolveRouterEvalBody]
