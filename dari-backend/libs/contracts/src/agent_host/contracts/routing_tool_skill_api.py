"""Wire contracts for routed tool and skill activity."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from .routing_api import RoutingToolSkillEvidenceSource, RoutingToolSkillMode


class RoutingToolSkillTopIdentityResponseBody(BaseModel):
    """Highest-volume person or unassigned API key for one item."""

    id: str
    identity_type: Literal["person", "api_key"]
    name: str
    detail: str
    uses: int


class RoutingToolSkillItemResponseBody(BaseModel):
    """Aggregate usage for one exact tool or skill identity."""

    capability_id: str
    observed_name: str
    uses: int
    identity_count: int
    top_identity: RoutingToolSkillTopIdentityResponseBody | None
    latest_at: datetime


class RoutingToolSkillSeriesPointResponseBody(BaseModel):
    """One tool or skill usage total within one activity time bucket."""

    bucket_start: datetime
    capability_id: str
    observed_name: str
    uses: int


class RoutingToolSkillActivityResponseBody(BaseModel):
    """Organization tool or skill usage for the selected activity filters."""

    from_at: datetime
    to_at: datetime
    bucket_seconds: int
    mode: RoutingToolSkillMode
    total_uses: int
    total_items: int
    items_truncated: bool
    items: list[RoutingToolSkillItemResponseBody]
    series: list[RoutingToolSkillSeriesPointResponseBody]
    selected_series_ids: list[str]


class RoutingToolSkillInventoryResponseBody(BaseModel):
    """One searchable, sorted page of exact tool or skill identities."""

    total_items: int
    items: list[RoutingToolSkillItemResponseBody]
    next_offset: int | None


class RoutingToolSkillIdentityApiKeyResponseBody(BaseModel):
    """API-key breakdown within a person or unassigned-key aggregate."""

    id: str
    label: str
    key_prefix: str
    uses: int


class RoutingToolSkillIdentityResponseBody(BaseModel):
    """One person or unassigned API key that used a tool or skill."""

    id: str
    identity_type: Literal["person", "api_key"]
    name: str
    detail: str
    uses: int
    latest_at: datetime
    api_keys: list[RoutingToolSkillIdentityApiKeyResponseBody]


class RoutingToolSkillVersionResponseBody(BaseModel):
    version: str | None
    uses: int
    latest_at: datetime


class RoutingToolSkillSourceResponseBody(BaseModel):
    source: RoutingToolSkillEvidenceSource
    uses: int


class RoutingToolSkillDetailResponseBody(BaseModel):
    """Focused usage and attribution for one exact tool or skill identity."""

    from_at: datetime
    to_at: datetime
    bucket_seconds: int
    mode: RoutingToolSkillMode
    item: RoutingToolSkillItemResponseBody
    series: list[RoutingToolSkillSeriesPointResponseBody]
    identities: list[RoutingToolSkillIdentityResponseBody]
    versions: list[RoutingToolSkillVersionResponseBody]
    sources: list[RoutingToolSkillSourceResponseBody]
