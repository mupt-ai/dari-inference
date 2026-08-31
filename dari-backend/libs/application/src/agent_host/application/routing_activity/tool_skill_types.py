"""Application models for structured tool and skill activity."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from agent_host.contracts import (
    RoutingSourceProtocol,
    RoutingToolSkillEvidenceSource,
)

ToolSkillMode = Literal["tools", "skills"]
ToolSkillSeriesMetric = Literal["uses", "file_reads", "activity"]
MAX_ACTIVITY_ITEMS = 1000
DEFAULT_SERIES_COUNT = 5
MAX_SELECTED_SERIES = 10
DEFAULT_SERIES_COVERAGE_PERCENT = 90
TOOL_SKILL_INVENTORY_DEFAULT_LIMIT = 20
TOOL_SKILL_INVENTORY_MAX_LIMIT = 100
ToolSkillInventorySort = Literal["name", "uses", "file_reads", "latest"]
SortDirection = Literal["asc", "desc"]


@dataclass(frozen=True, slots=True)
class RoutingToolSkillTopIdentity:
    id: str
    identity_type: Literal["person", "api_key"]
    name: str
    detail: str
    uses: int
    file_reads: int = 0


@dataclass(frozen=True, slots=True)
class RoutingToolSkillItem:
    capability_id: str
    observed_name: str
    uses: int
    identity_count: int
    top_identity: RoutingToolSkillTopIdentity | None
    latest_at: datetime
    file_reads: int = 0


@dataclass(frozen=True, slots=True)
class RoutingToolSkillSeriesPoint:
    bucket_start: datetime
    capability_id: str
    observed_name: str
    uses: int
    file_reads: int = 0


@dataclass(frozen=True, slots=True)
class RoutingToolSkillAggregateSeriesPoint:
    bucket_start: datetime
    uses: int
    file_reads: int = 0


@dataclass(frozen=True, slots=True)
class RoutingToolSkillActivity:
    start: datetime
    end: datetime
    bucket_seconds: int
    mode: ToolSkillMode
    total_uses: int
    total_items: int
    items_truncated: bool
    items: tuple[RoutingToolSkillItem, ...]
    series: tuple[RoutingToolSkillSeriesPoint, ...]
    aggregate_series: tuple[RoutingToolSkillAggregateSeriesPoint, ...]
    selected_series_ids: tuple[str, ...]
    total_file_reads: int = 0


@dataclass(frozen=True, slots=True)
class RoutingToolSkillInventoryQuery:
    search: str = ""
    sort_by: ToolSkillInventorySort = "uses"
    sort_direction: SortDirection = "desc"
    limit: int = TOOL_SKILL_INVENTORY_DEFAULT_LIMIT
    offset: int = 0


@dataclass(frozen=True, slots=True)
class RoutingToolSkillInventoryPage:
    total_items: int
    items: tuple[RoutingToolSkillItem, ...]
    next_offset: int | None


@dataclass(frozen=True, slots=True)
class RoutingToolSkillIdentityApiKey:
    id: str
    label: str
    key_prefix: str
    uses: int
    file_reads: int = 0


@dataclass(frozen=True, slots=True)
class RoutingToolSkillIdentity:
    id: str
    identity_type: Literal["person", "api_key"]
    name: str
    detail: str
    uses: int
    latest_at: datetime
    api_keys: tuple[RoutingToolSkillIdentityApiKey, ...]
    file_reads: int = 0


@dataclass(frozen=True, slots=True)
class RoutingToolSkillVersion:
    version: str | None
    uses: int
    latest_at: datetime
    file_reads: int = 0


@dataclass(frozen=True, slots=True)
class RoutingToolSkillSource:
    source: RoutingToolSkillEvidenceSource
    uses: int
    file_reads: int = 0


@dataclass(frozen=True, slots=True)
class RoutingToolSkillOrigin:
    capability_id: str
    source_protocol: RoutingSourceProtocol
    evidence_source: RoutingToolSkillEvidenceSource
    uses: int
    file_reads: int = 0


@dataclass(frozen=True, slots=True)
class RoutingToolSkillDetail:
    start: datetime
    end: datetime
    bucket_seconds: int
    mode: ToolSkillMode
    item: RoutingToolSkillItem
    series: tuple[RoutingToolSkillSeriesPoint, ...]
    identities: tuple[RoutingToolSkillIdentity, ...]
    versions: tuple[RoutingToolSkillVersion, ...]
    sources: tuple[RoutingToolSkillSource, ...]
    origins: tuple[RoutingToolSkillOrigin, ...] = ()
