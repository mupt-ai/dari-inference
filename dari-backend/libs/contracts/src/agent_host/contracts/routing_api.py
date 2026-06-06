"""Contracts for org-scoped Dari routers."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


ProviderKeys = dict[str, str]


class CreateRouterPayload(BaseModel):
    """Create one model router."""

    name: str = Field(min_length=1, max_length=120)
    enabled_models: list[str] = Field(min_length=1)
    provider_keys: ProviderKeys


class UpdateRouterPayload(BaseModel):
    """Update one model router."""

    name: str = Field(min_length=1, max_length=120)
    enabled_models: list[str] = Field(min_length=1)
    provider_keys: ProviderKeys


class RouterResponseBody(BaseModel):
    """Public summary for one model router."""

    id: str
    name: str
    enabled_models: list[str]
    providers: list[str]
    created_by_user_id: str
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None


class RoutersResponseBody(BaseModel):
    """List of model routers for one organization."""

    routers: list[RouterResponseBody]


class ResolveRouterPayload(BaseModel):
    """Internal request to resolve a router and caller key."""

    api_key: str


class ResolveRouterResponseBody(BaseModel):
    """Internal response containing router config and decrypted provider keys."""

    organization_id: str
    enabled_models: list[str]
    provider_keys: ProviderKeys
