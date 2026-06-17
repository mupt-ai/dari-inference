from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from fastapi import HTTPException
import pytest

from agent_host.contracts import (
    AdminGrantCreditsPayload,
    AdminRouterModelCostPayload,
    AdminRouterModelPayload,
    AdminUpdateOrganizationLimitsPayload,
    AdminUpdateRouterModelCatalogPayload,
    AdminUpdateRouterRetentionPayload,
)
from app.routes.v1.admin import views as admin_views


NOW = datetime(2026, 5, 17, tzinfo=UTC)


class FakeAdminService:
    def __init__(self, error: Exception) -> None:
        self.error = error

    async def get_organization_detail(self, *args: Any, **kwargs: Any) -> object:
        raise self.error

    async def update_organization_limits(self, *args: Any, **kwargs: Any) -> object:
        raise self.error

    async def update_router_retention(self, *args: Any, **kwargs: Any) -> object:
        raise self.error

    async def grant_credits(self, *args: Any, **kwargs: Any) -> object:
        raise self.error


@pytest.mark.asyncio
async def test_update_admin_router_model_catalog_translates_validation_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def raise_value_error(*args: Any, **kwargs: Any) -> object:
        raise ValueError("bad catalog")

    monkeypatch.setattr(
        admin_views,
        "replace_router_model_catalog",
        raise_value_error,
    )

    with pytest.raises(HTTPException) as exc_info:
        await admin_views.update_admin_router_model_catalog(
            AdminUpdateRouterModelCatalogPayload(
                models=[
                    AdminRouterModelPayload(
                        id="openai/gpt-test",
                        provider="openai",
                        display_name="GPT Test",
                        cost=AdminRouterModelCostPayload(
                            input=Decimal("1"),
                            output=Decimal("2"),
                        ),
                    )
                ]
            ),
            _admin_user_id="admin_123",
            session=object(),
        )

    assert exc_info.value.status_code == 400


@pytest.mark.asyncio
async def test_get_admin_organization_detail_translates_lookup_errors() -> None:
    with pytest.raises(HTTPException) as exc_info:
        await admin_views.get_admin_organization_detail(
            "org_123",
            _admin_user_id="admin_123",
            session=object(),
            admin_service=FakeAdminService(LookupError("missing")),
        )

    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "status_code"),
    [
        (LookupError("missing"), 404),
        (ValueError("bad limit"), 400),
    ],
)
async def test_update_admin_organization_limits_translates_errors(
    error: Exception,
    status_code: int,
) -> None:
    with pytest.raises(HTTPException) as exc_info:
        await admin_views.update_admin_organization_limits(
            "org_123",
            AdminUpdateOrganizationLimitsPayload(outstanding_message_limit=1),
            _admin_user_id="admin_123",
            session=object(),
            admin_service=FakeAdminService(error),
        )

    assert exc_info.value.status_code == status_code


@pytest.mark.asyncio
async def test_update_admin_router_retention_translates_lookup_errors() -> None:
    with pytest.raises(HTTPException) as exc_info:
        await admin_views.update_admin_router_retention(
            "org_123",
            "rtr_123",
            AdminUpdateRouterRetentionPayload(zdr=True),
            _admin_user_id="admin_123",
            session=object(),
            admin_service=FakeAdminService(LookupError("missing")),
        )

    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
async def test_grant_admin_credits_translates_lookup_errors() -> None:
    with pytest.raises(HTTPException) as exc_info:
        await admin_views.grant_admin_credits(
            AdminGrantCreditsPayload(
                organization_id="org_123",
                amount_usd=Decimal("1"),
                note=None,
                expires_at=NOW,
            ),
            admin_user_id="admin_123",
            session=object(),
            admin_service=FakeAdminService(LookupError("missing")),
        )

    assert exc_info.value.status_code == 404
