"""HTTP transport schemas for platform admin endpoints."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from pydantic import BaseModel, ConfigDict, Field

from .reasoning_api import ReasoningEffort


class AdminAgentSummaryResponseBody(BaseModel):
    """One agent shown in the admin dashboard."""

    id: str
    name: str
    organization_id: str
    organization_name: str
    created_at: datetime
    deleted_at: datetime | None = None
    total_cost_usd: Decimal
    session_count: int


class AdminRouterSummaryResponseBody(BaseModel):
    """One router shown in the admin dashboard."""

    id: str
    name: str
    organization_id: str
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = None
    enabled_models: list[str]
    providers: list[str]
    routing_strategy: str
    zdr: bool


class AdminUserSummaryResponseBody(BaseModel):
    """One organization member shown in the admin dashboard."""

    user_id: str
    email: str
    display_name: str | None = None
    created_at: datetime
    session_count: int
    total_cost_usd: Decimal


class AdminOrganizationSummaryResponseBody(BaseModel):
    """One organization shown in the admin dashboard."""

    id: str
    name: str
    slug: str
    created_by_user_id: str
    created_by_email: str
    created_at: datetime
    deleted_at: datetime | None = None
    credit_granted_usd: Decimal
    credit_used_usd: Decimal
    credit_remaining_usd: Decimal
    outstanding_message_limit: int
    agent_count: int
    session_count: int


class AdminOrganizationSearchResponseBody(BaseModel):
    """Search results for platform admin organization lookup."""

    organizations: list[AdminOrganizationSummaryResponseBody]


class AdminOrganizationDetailResponseBody(BaseModel):
    """Admin dashboard data scoped to one organization."""

    organization: AdminOrganizationSummaryResponseBody
    users: list[AdminUserSummaryResponseBody]
    agents: list[AdminAgentSummaryResponseBody]
    routers: list[AdminRouterSummaryResponseBody]


class AdminGrantCreditsPayload(BaseModel):
    """Grant managed-runtime credits to an organization."""

    model_config = ConfigDict(extra="forbid")

    organization_id: str = Field(min_length=1)
    amount_usd: Decimal = Field(gt=0)
    note: str | None = Field(default=None, max_length=1000)
    expires_at: datetime | None = None


class AdminUpdateOrganizationLimitsPayload(BaseModel):
    """Update admin-managed organization limits."""

    model_config = ConfigDict(extra="forbid")

    outstanding_message_limit: int = Field(ge=1)


class AdminUpdateRouterRetentionPayload(BaseModel):
    """Update admin-managed router retention settings."""

    model_config = ConfigDict(extra="forbid")

    zdr: bool


class AdminCreditGrantResponseBody(BaseModel):
    """Created admin credit grant."""

    id: str
    organization_id: str
    amount_usd: Decimal
    note: str | None = None
    expires_at: datetime | None = None
    created_at: datetime
    created_by_user_id: str


class AdminPublicBenchmarkAliasResponseBody(BaseModel):
    """One admin-managed public benchmark model alias."""

    id: str
    source_id: str
    eval_id: str | None = None
    upstream_label: str
    dari_model_slug: str
    thinking_level: ReasoningEffort
    notes: str | None = None
    created_by_user_id: str | None = None
    updated_by_user_id: str | None = None
    created_at: datetime
    updated_at: datetime


class AdminPublicBenchmarkAliasListResponseBody(BaseModel):
    """Admin-managed public benchmark model aliases."""

    aliases: list[AdminPublicBenchmarkAliasResponseBody]


class AdminCreatePublicBenchmarkAliasPayload(BaseModel):
    """Create one public benchmark model alias."""

    model_config = ConfigDict(extra="forbid")

    source_id: str = Field(min_length=1)
    eval_id: str | None = Field(default=None, min_length=1)
    upstream_label: str = Field(min_length=1, max_length=500)
    dari_model_slug: str = Field(min_length=1)
    thinking_level: ReasoningEffort = "medium"
    notes: str | None = Field(default=None, max_length=1000)


class AdminUpdatePublicBenchmarkAliasPayload(BaseModel):
    """Update one public benchmark model alias."""

    model_config = ConfigDict(extra="forbid")

    dari_model_slug: str = Field(min_length=1)
    thinking_level: ReasoningEffort
    notes: str | None = Field(default=None, max_length=1000)


class AdminPublicBenchmarkSyncResultResponseBody(BaseModel):
    """Outcome of one public benchmark sync run entry."""

    eval_id: str
    score_count: int
    inactive_score_count: int
    skipped: bool
    error: str | None = None
    unmapped_labels: list[str]


class AdminPublicBenchmarkSyncResponseBody(BaseModel):
    """Outcome of an admin-triggered public benchmark sync run."""

    results: list[AdminPublicBenchmarkSyncResultResponseBody]
