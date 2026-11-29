"""HTTP transport schemas for platform admin endpoints."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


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
    email: str | None = None
    phone: str | None = None
    display_name: str | None = None
    created_at: datetime
    total_cost_usd: Decimal


class AdminOrganizationSummaryResponseBody(BaseModel):
    """One organization shown in the admin dashboard."""

    id: str
    name: str
    slug: str
    created_by_user_id: str
    created_by_email: str | None = None
    created_at: datetime
    deleted_at: datetime | None = None
    credit_granted_usd: Decimal
    credit_used_usd: Decimal
    credit_remaining_usd: Decimal
    billing_plan: Literal["free", "pro"]
    # Granted by a platform admin rather than paid for.
    complimentary_pro: bool


class AdminOrganizationSearchResponseBody(BaseModel):
    """Search results for platform admin organization lookup."""

    organizations: list[AdminOrganizationSummaryResponseBody]


class AdminLinkTermsResponseBody(BaseModel):
    """What an organization pays for Dari Link: each month's users beyond the
    free ones, at a price each. None where it has the standard terms."""

    free_users_per_month: int | None
    price_per_user_usd: Decimal | None
    standard_free_users_per_month: int
    standard_price_per_user_usd: Decimal


class AdminOrganizationDetailResponseBody(BaseModel):
    """Admin dashboard data scoped to one organization."""

    organization: AdminOrganizationSummaryResponseBody
    users: list[AdminUserSummaryResponseBody]
    routers: list[AdminRouterSummaryResponseBody]
    link_terms: AdminLinkTermsResponseBody


class AdminUpdateLinkTermsPayload(BaseModel):
    """Give an organization its own Dari Link terms; None restores the
    standard one."""

    model_config = ConfigDict(extra="forbid")

    free_users_per_month: int | None = Field(ge=0)
    price_per_user_usd: Decimal | None = Field(ge=0, max_digits=12, decimal_places=6)


class AdminGrantCreditsPayload(BaseModel):
    """Grant credits to an organization."""

    model_config = ConfigDict(extra="forbid")

    organization_id: str = Field(min_length=1)
    amount_usd: Decimal = Field(gt=0)
    note: str | None = Field(default=None, max_length=1000)
    expires_at: datetime | None = None


class AdminUpdateRouterRetentionPayload(BaseModel):
    """Update admin-managed router retention settings."""

    model_config = ConfigDict(extra="forbid")

    zdr: bool


class AdminUpdateComplimentaryProPayload(BaseModel):
    """Grant or revoke complimentary Pro for an organization."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool


class AdminEraseUserPayload(BaseModel):
    """Erase one user; the email must match as a typed confirmation."""

    model_config = ConfigDict(extra="forbid")

    confirm_email: str = Field(min_length=1)


class AdminEraseUserResponseBody(BaseModel):
    """What one user erasure removed."""

    user_id: str
    erased_organization_ids: list[str]
    left_organization_ids: list[str]
    credentials_wiped: int
    api_keys_revoked: int
    routing_requests_deleted: int
    blobs_deleted: int


class AdminCreditGrantResponseBody(BaseModel):
    """Created admin credit grant."""

    id: str
    organization_id: str
    amount_usd: Decimal
    note: str | None = None
    expires_at: datetime | None = None
    created_at: datetime
    created_by_user_id: str
