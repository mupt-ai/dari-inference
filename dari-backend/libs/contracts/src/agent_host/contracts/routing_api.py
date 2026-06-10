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
RoutingStrategy = Literal["slm", "heuristic"]


class RouterHeuristicConfigBody(BaseModel):
    """Weighted scoring config for heuristic routing."""

    model_config = ConfigDict(extra="forbid")

    performance_weight: float = Field(ge=0, le=1)
    price_weight: float = Field(ge=0, le=1)
    eval_weights: dict[str, float] = Field(default_factory=dict)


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
    routing_strategy: RoutingStrategy = "slm"
    heuristic_config: RouterHeuristicConfigBody | None = None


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
    routing_strategy: RoutingStrategy | None = None
    heuristic_config: RouterHeuristicConfigBody | None = None


class RouterModelCostResponseBody(BaseModel):
    """Per-token-unit router model cost metadata."""

    input: float
    output: float


class RouterModelResponseBody(BaseModel):
    """One model available for router selection."""

    id: str
    provider: str
    display_name: str
    cost: RouterModelCostResponseBody


class RouterModelGroupResponseBody(BaseModel):
    """One provider group in the router model catalog."""

    provider: str
    provider_label: str
    models: list[RouterModelResponseBody]


class RouterModelCatalogResponseBody(BaseModel):
    """Models available for router selection."""

    groups: list[RouterModelGroupResponseBody]


class RouterEvalSummaryResponseBody(BaseModel):
    """One eval scorecard imported into a router response."""

    id: str
    name: str
    description: str | None
    min_score: float
    max_score: float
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
    routing_strategy: RoutingStrategy
    heuristic_config: RouterHeuristicConfigBody | None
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
    min_score: float
    max_score: float
    source_kind: EvalSourceKind
    scores: list[ResolveRouterEvalScoreBody]


class ResolveRouterResponseBody(BaseModel):
    """Internal response containing router config and decrypted provider keys."""

    organization_id: str
    enabled_models: list[str]
    provider_keys: ProviderKeys
    provider_key_sources: ProviderKeySources
    evals: list[ResolveRouterEvalBody]
    routing_strategy: RoutingStrategy = "slm"
    heuristic_config: RouterHeuristicConfigBody | None = None
    model_prices: dict[str, RouterModelCostResponseBody] = Field(default_factory=dict)
