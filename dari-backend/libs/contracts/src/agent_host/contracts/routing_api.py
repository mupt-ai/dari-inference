"""Contracts for org-scoped Dari routers."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


ProviderKeySource = Literal["user", "managed"]
ProviderKeys = dict[str, str]
ProviderKeySources = dict[str, ProviderKeySource]


class CreateRouterPayload(BaseModel):
    """Create one model router."""

    name: str = Field(min_length=1, max_length=120)
    enabled_models: list[str] = Field(min_length=1)
    provider_keys: ProviderKeys = Field(default_factory=dict)
    provider_key_sources: ProviderKeySources | None = None


class UpdateRouterPayload(BaseModel):
    """Update one model router."""

    name: str = Field(min_length=1, max_length=120)
    enabled_models: list[str] = Field(min_length=1)
    provider_keys: ProviderKeys = Field(default_factory=dict)
    provider_key_sources: ProviderKeySources | None = None


class RouterResponseBody(BaseModel):
    """Public summary for one model router."""

    id: str
    name: str
    enabled_models: list[str]
    providers: list[str]
    provider_key_sources: ProviderKeySources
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
    provider_key_sources: ProviderKeySources
