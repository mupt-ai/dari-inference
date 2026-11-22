from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from fastapi import HTTPException
import pytest

from agent_host.application import UserErasureResult
from agent_host.contracts import (
    AdminEraseUserPayload,
    AdminGrantCreditsPayload,
    AdminUpdateComplimentaryProPayload,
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

    async def organization_summary(self, *args: Any, **kwargs: Any) -> object:
        raise self.error

    async def grant_credits(self, *args: Any, **kwargs: Any) -> object:
        raise self.error


async def _assert_http(coro: Any, status_code: int) -> None:
    with pytest.raises(HTTPException) as exc_info:
        await coro
    assert exc_info.value.status_code == status_code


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


class _OkAdminService:
    async def organization_summary(self, *args: Any, **kwargs: Any) -> object:
        return object()


class _FakeBillingService:
    def __init__(self, error: Exception) -> None:
        self.error = error

    async def grant_complimentary_pro(self, *args: Any, **kwargs: Any) -> object:
        raise self.error

    async def revoke_complimentary_pro(self, *args: Any, **kwargs: Any) -> object:
        raise self.error


@pytest.mark.asyncio
async def test_update_admin_complimentary_pro_translates_errors() -> None:
    async def call(admin_service: object, billing_service: object, enabled: bool):
        return await admin_views.update_admin_complimentary_pro(
            "org_123",
            AdminUpdateComplimentaryProPayload(enabled=enabled),
            _admin_user_id="admin_123",
            session=object(),
            admin_service=admin_service,
            billing_service=billing_service,
        )

    with pytest.raises(HTTPException) as missing:
        await call(_OkAdminService(), _FakeBillingService(LookupError("missing")), True)
    with pytest.raises(HTTPException) as not_complimentary:
        await call(_OkAdminService(), _FakeBillingService(ValueError("no comp")), False)
    with pytest.raises(HTTPException) as unconfigured:
        await call(
            _OkAdminService(), _FakeBillingService(RuntimeError("no coupon")), True
        )

    assert missing.value.status_code == 404
    assert not_complimentary.value.status_code == 400
    assert unconfigured.value.status_code == 503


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


class _FakeErasureService:
    def __init__(self, outcome: UserErasureResult | Exception) -> None:
        self.outcome = outcome

    async def erase_user(self, *args: Any, **kwargs: Any) -> UserErasureResult:
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


@pytest.mark.asyncio
async def test_erase_admin_user_returns_result_and_translates_errors() -> None:
    async def call(outcome: UserErasureResult | Exception) -> Any:
        return await admin_views.erase_admin_user(
            "usr_123",
            AdminEraseUserPayload(confirm_email="user@example.test"),
            _admin_user_id="admin_123",
            session=object(),
            erasure_service=_FakeErasureService(outcome),
        )

    body = await call(
        UserErasureResult(
            user_id="usr_123",
            erased_organization_ids=["org_personal"],
            left_organization_ids=[],
            credentials_wiped=1,
            api_keys_revoked=1,
            routing_requests_deleted=3,
            blobs_deleted=6,
        )
    )
    assert body.erased_organization_ids == ["org_personal"]
    assert body.blobs_deleted == 6
    await _assert_http(call(LookupError("missing")), 404)
    await _assert_http(call(ValueError("mismatch")), 400)
