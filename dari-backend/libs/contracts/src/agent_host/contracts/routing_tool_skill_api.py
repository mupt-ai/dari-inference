"""Wire contracts for routed tool and skill activity."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from .routing_api import (
    RoutingSourceProtocol,
    RoutingToolSkillEvidenceSource,
    RoutingToolSkillMode,
)


class RoutingToolSkillTopIdentityResponseBody(BaseModel):
    """Highest-volume person or unassigned API key for one item."""

    id: str
    identity_type: Literal["person", "api_key"]
    name: str
    detail: str
    uses: int
    file_reads: int = 0


class RoutingToolSkillItemResponseBody(BaseModel):
    """Aggregate usage for one exact tool or logical skill-name group.

    ``capability_id`` is the exact capability ID in Tools mode and the normalized
    skill name used as the group key in Skills mode. Exact skill capability IDs
    remain available in the detail response's ``origins``.
    """

    capability_id: str
    observed_name: str
    uses: int
    identity_count: int
    top_identity: RoutingToolSkillTopIdentityResponseBody | None
    latest_at: datetime
    file_reads: int = 0


class RoutingToolSkillSeriesPointResponseBody(BaseModel):
    """One tool identity or logical skill group within an activity bucket."""

    bucket_start: datetime
    capability_id: str
    observed_name: str
    uses: int
    file_reads: int = 0


class RoutingToolSkillAggregateSeriesPointResponseBody(BaseModel):
    """All logical skills observed within one activity bucket."""

    bucket_start: datetime
    uses: int
    file_reads: int = 0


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
    aggregate_series: list[RoutingToolSkillAggregateSeriesPointResponseBody]
    selected_series_ids: list[str]
    total_file_reads: int = 0


class RoutingToolSkillInventoryResponseBody(BaseModel):
    """One searchable page of exact tools or logical skill-name groups."""

    total_items: int
    items: list[RoutingToolSkillItemResponseBody]
    next_offset: int | None


class RoutingToolSkillIdentityApiKeyResponseBody(BaseModel):
    """API-key breakdown within a person or unassigned-key aggregate."""

    id: str
    label: str
    key_prefix: str
    uses: int
    file_reads: int = 0


class RoutingToolSkillIdentityResponseBody(BaseModel):
    """One person or unassigned API key that used a tool or skill."""

    id: str
    identity_type: Literal["person", "api_key"]
    name: str
    detail: str
    uses: int
    latest_at: datetime
    api_keys: list[RoutingToolSkillIdentityApiKeyResponseBody]
    file_reads: int = 0


class RoutingToolSkillVersionResponseBody(BaseModel):
    version: str | None
    uses: int
    latest_at: datetime
    file_reads: int = 0


class RoutingToolSkillSourceResponseBody(BaseModel):
    source: RoutingToolSkillEvidenceSource
    uses: int
    file_reads: int = 0


class RoutingToolSkillOriginResponseBody(BaseModel):
    """One exact harness capability contributing to a grouped skill."""

    capability_id: str
    source_protocol: RoutingSourceProtocol
    evidence_source: RoutingToolSkillEvidenceSource
    uses: int
    file_reads: int = 0


class RoutingToolSkillDetailResponseBody(BaseModel):
    """Focused usage for one exact tool or logical skill-name group."""

    from_at: datetime
    to_at: datetime
    bucket_seconds: int
    mode: RoutingToolSkillMode
    item: RoutingToolSkillItemResponseBody
    series: list[RoutingToolSkillSeriesPointResponseBody]
    identities: list[RoutingToolSkillIdentityResponseBody]
    versions: list[RoutingToolSkillVersionResponseBody]
    sources: list[RoutingToolSkillSourceResponseBody]
    origins: list[RoutingToolSkillOriginResponseBody]
