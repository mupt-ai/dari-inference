"""Routing API key request and response schemas."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


ROUTING_API_KEY_LABEL_MAX_LENGTH = 255


class RoutingApiKeyResponseBody(BaseModel):
    """Non-secret routing API key metadata."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    label: str
    key_prefix: str
    created_at: datetime
    last_used_at: datetime | None = None
    revoked_at: datetime | None = None


class RoutingApiKeysResponseBody(BaseModel):
    """Routing API key list response."""

    api_keys: list[RoutingApiKeyResponseBody]


class CreateRoutingApiKeyPayload(BaseModel):
    """Create routing API key request payload."""

    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=ROUTING_API_KEY_LABEL_MAX_LENGTH)


class IssuedRoutingApiKeyResponseBody(RoutingApiKeyResponseBody):
    """Secret-bearing routing API key issuance response."""

    api_key: str
