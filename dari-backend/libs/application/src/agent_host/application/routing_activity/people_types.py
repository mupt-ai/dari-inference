"""Data types for People & Keys routing activity."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from agent_host.contracts import ReasoningEffort

RoutingActivityIdentityScope = Literal["all", "people", "keys"]
RoutingActivityIdentitySort = Literal[
    "identity",
    "keys",
    "conversations",
    "messages",
    "tokens",
    "spend",
    "last_active",
]
RoutingActivitySortDirection = Literal["asc", "desc"]

PEOPLE_KEYS_DEFAULT_LIMIT = 20
PEOPLE_KEYS_MAX_LIMIT = 100
PEOPLE_COMPARISON_MAX_USERS = 10


@dataclass(frozen=True, slots=True)
class RoutingActivityPeopleKeysQuery:
    search: str = ""
    identity_scope: RoutingActivityIdentityScope = "all"
    sort_by: RoutingActivityIdentitySort = "last_active"
    sort_direction: RoutingActivitySortDirection = "desc"
    limit: int = PEOPLE_KEYS_DEFAULT_LIMIT
    offset: int = 0


@dataclass(frozen=True, slots=True)
class RoutingActivityIdentityApiKey:
    id: str
    label: str
    key_prefix: str
    status: str
    model_steps: int


@dataclass(frozen=True, slots=True)
class RoutingActivityIdentityModelMix:
    model: str
    thinking_level: ReasoningEffort | None
    provider: str | None
    model_steps: int


@dataclass(frozen=True, slots=True)
class RoutingActivityIdentity:
    id: str
    identity_type: str
    user_id: str | None
    api_key_id: str | None
    name: str
    email: str | None
    api_keys: tuple[RoutingActivityIdentityApiKey, ...]
    conversations: int
    messages_sent: int
    model_steps: int
    provider_total_tokens: int
    provider_cache_read_tokens: int
    provider_spend_usd: str | None
    latest_at: datetime
    model_mix: tuple[RoutingActivityIdentityModelMix, ...]


@dataclass(frozen=True, slots=True)
class RoutingActivityActivePeoplePoint:
    bucket_start: datetime
    active_people: int


@dataclass(frozen=True, slots=True)
class RoutingActivityComparisonUser:
    id: str
    name: str
    email: str


@dataclass(frozen=True, slots=True)
class RoutingActivityPersonSeriesPoint:
    bucket_start: datetime
    user_id: str
    messages_sent: int
    model_steps: int
    conversations: int
    provider_total_tokens: int
    provider_spend_usd: str | None


@dataclass(frozen=True, slots=True)
class RoutingActivityPeopleKeys:
    start: datetime
    end: datetime
    identities: tuple[RoutingActivityIdentity, ...]
    identity_count: int
    limit: int
    offset: int
    next_offset: int | None


@dataclass(frozen=True, slots=True)
class RoutingActivityPeopleSeries:
    start: datetime
    end: datetime
    bucket_seconds: int
    active_people_series: tuple[RoutingActivityActivePeoplePoint, ...]
    comparison_users: tuple[RoutingActivityComparisonUser, ...]
    people_series: tuple[RoutingActivityPersonSeriesPoint, ...]
