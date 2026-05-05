"""HTTP transport schemas for platform admin endpoints."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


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


class AdminUserSummaryResponseBody(BaseModel):
    """One platform user shown in the admin dashboard."""

    user_id: str
    email: str
    display_name: str | None = None
    created_at: datetime
    organization_count: int
    agent_count: int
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


class AdminOverviewResponseBody(BaseModel):
    """Platform admin dashboard overview."""

    users: list[AdminUserSummaryResponseBody]
    organizations: list[AdminOrganizationSummaryResponseBody]
    agents: list[AdminAgentSummaryResponseBody]


class AdminGrantCreditsPayload(BaseModel):
    """Grant managed-runtime credits to an organization."""

    model_config = ConfigDict(extra="forbid")

    organization_id: str = Field(min_length=1)
    amount_usd: Decimal = Field(gt=0)
    note: str | None = Field(default=None, max_length=1000)
    expires_at: datetime | None = None


class AdminCreditGrantResponseBody(BaseModel):
    """Created admin credit grant."""

    id: str
    organization_id: str
    amount_usd: Decimal
    note: str | None = None
    expires_at: datetime | None = None
    created_at: datetime
    created_by_user_id: str
