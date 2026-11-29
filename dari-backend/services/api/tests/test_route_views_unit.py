"""Focused unit tests for route-level response and exception translation."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from fastapi import HTTPException
import pytest

from agent_host.application import (
    StripeSubscription,
    CostSummary,
    CreatedCheckoutSession,
    LlmCostBreakdown,
    OrganizationAccessError,
    OrganizationApiKeyNotFoundError,
    OrganizationInvitationEmailError,
    OrganizationInvitationError,
    OrganizationMemberNotFoundError,
    OrganizationMemberRoleConflictError,
    OrganizationMembershipLimitExceededError,
    OrganizationNotFoundError,
    OrganizationPermissionError,
)
from agent_host.contracts import (
    CreateCreditCheckoutSessionPayload,
    CreateOrganizationApiKeyPayload,
    CreateOrganizationPayload,
    EnsureManagedCliApiKeyPayload,
    InviteOrganizationMemberPayload,
    IssuedOrganizationApiKey,
    OrganizationApiKeySummary,
    OrganizationInvitationSummary,
    OrganizationMemberSummary,
    OrganizationSummary,
    SetOrganizationApiKeyAttributionPayload,
    UpdateOrganizationMemberRolePayload,
    UpdateOrganizationPayload,
)
from agent_host.domain import OrganizationApiKeyKind, OrganizationRole
from app.dependencies import OrganizationRouteAuthContext
from app.routes.v1.billing import views as billing_views
from app.routes.v1.organizations import views as organization_views


NOW = datetime(2026, 5, 17, tzinfo=UTC)


class FakeService:
    def __init__(self, *, result: Any = None, exc: Exception | None = None) -> None:
        self.result = result
        self.exc = exc
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    def __getattr__(self, name: str) -> Any:
        async def method(*args: Any, **kwargs: Any) -> Any:
            self.calls.append((name, args, kwargs))
            if self.exc is not None:
                raise self.exc
            return self.result

        return method


class FakeRequest:
    def __init__(self, payload: bytes) -> None:
        self._payload = payload

    async def body(self) -> bytes:
        return self._payload


def _org_route_auth() -> OrganizationRouteAuthContext:
    return OrganizationRouteAuthContext(organization_id="org_123", user_id="user_123")


def _org() -> OrganizationSummary:
    return OrganizationSummary(
        id="org_123",
        name="Test Org",
        slug="test-org",
        role=OrganizationRole.OWNER,
        created_at=NOW,
    )


def _member() -> OrganizationMemberSummary:
    return OrganizationMemberSummary(
        user_id="user_123",
        email="user@example.test",
        phone=None,
        display_name="User",
        role=OrganizationRole.MEMBER,
        created_at=NOW,
    )


def _invitation() -> OrganizationInvitationSummary:
    return OrganizationInvitationSummary(
        id="invite_123",
        email="teammate@example.test",
        role=OrganizationRole.ADMIN,
        created_at=NOW,
    )


def _api_key() -> OrganizationApiKeySummary:
    return OrganizationApiKeySummary(
        id="key_123",
        label="test key",
        key_prefix="dari_test",
        key_kind=OrganizationApiKeyKind.MANUAL,
        key_type="management",
        created_by_user_id="user_123",
        created_for_user_id=None,
        attributed_to_user_id=None,
        device_name=None,
        created_at=NOW,
    )


def _issued_api_key() -> IssuedOrganizationApiKey:
    return IssuedOrganizationApiKey(
        api_key="dari_test_secret",
        metadata=_api_key(),
    )


def _cost_summary() -> CostSummary:
    return CostSummary(
        scope_kind="organization",
        scope_id="org_123",
        total_cost_usd=Decimal("1.23"),
        event_count=2,
        llm=LlmCostBreakdown(
            event_count=1,
            total_cost_usd=Decimal("1.00"),
            input_tokens=10,
            cached_input_tokens=2,
            reasoning_tokens=3,
            output_tokens=4,
        ),
        cost_by_provider={"fireworks": Decimal("1.00")},
        credit_remaining_usd=Decimal("5.00"),
        billing_plan="free",
    )


async def _assert_http_exception(coro: Any, status_code: int) -> None:
    with pytest.raises(HTTPException) as exc_info:
        await coro
    assert exc_info.value.status_code == status_code


@pytest.mark.asyncio
async def test_organization_usage_route_translates_success_and_errors() -> None:
    org_service = FakeService()
    cost_service = FakeService(result=_cost_summary())

    response = await organization_views.get_organization_usage(
        "org_123",
        session=object(),
        user_id="user_123",
        organization_service=org_service,
        cost_event_service=cost_service,
    )

    assert response.scope_id == "org_123"
    assert response.total_cost_usd == Decimal("1.23")
    assert org_service.calls[0][0] == "require_membership"
    assert cost_service.calls[0][2]["principal_id"] == "org_123"

    for exc, status_code in (
        (OrganizationNotFoundError("missing"), 404),
        (OrganizationAccessError("forbidden"), 403),
    ):
        await _assert_http_exception(
            organization_views.get_organization_usage(
                "org_123",
                session=object(),
                user_id="user_123",
                organization_service=FakeService(exc=exc),
                cost_event_service=cost_service,
            ),
            status_code,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("view_name", "args", "result", "branches"),
    [
        (
            "create_organization",
            (CreateOrganizationPayload(name="Team"),),
            _org(),
            [
                (OrganizationMembershipLimitExceededError("limit"), 409),
                (OrganizationAccessError("bad account"), 400),
                (ValueError("bad name"), 400),
            ],
        ),
        (
            "accept_invitation",
            ("invite_123",),
            _org(),
            [
                (OrganizationInvitationError("stale"), 409),
                (OrganizationMembershipLimitExceededError("limit"), 409),
                (OrganizationNotFoundError("missing"), 404),
                (OrganizationAccessError("wrong user"), 403),
            ],
        ),
        (
            "get_organization",
            ("org_123",),
            _org(),
            [
                (OrganizationNotFoundError("missing"), 404),
                (OrganizationAccessError("forbidden"), 403),
            ],
        ),
        (
            "update_organization",
            ("org_123", UpdateOrganizationPayload(name="Renamed Team")),
            _org(),
            [
                (OrganizationNotFoundError("missing"), 404),
                (OrganizationAccessError("forbidden"), 403),
                (OrganizationPermissionError("owner only"), 403),
                (ValueError("bad name"), 400),
            ],
        ),
        (
            "delete_organization",
            ("org_123",),
            _org(),
            [
                (OrganizationNotFoundError("missing"), 404),
                (OrganizationAccessError("forbidden"), 403),
                (OrganizationPermissionError("owner only"), 403),
            ],
        ),
        (
            "list_members",
            (),
            [_member()],
            [
                (OrganizationNotFoundError("missing"), 404),
                (OrganizationAccessError("forbidden"), 403),
            ],
        ),
        (
            "update_member_role",
            (
                "user_123",
                UpdateOrganizationMemberRolePayload(
                    role=OrganizationRole.ADMIN,
                    expected_role=OrganizationRole.MEMBER,
                ),
            ),
            _member(),
            [
                (OrganizationNotFoundError("missing org"), 404),
                (OrganizationMemberNotFoundError("missing member"), 404),
                (OrganizationAccessError("forbidden"), 403),
                (OrganizationPermissionError("owner required"), 403),
                (OrganizationMemberRoleConflictError("stale role"), 409),
            ],
        ),
        (
            "invite_member",
            (
                InviteOrganizationMemberPayload(
                    email="teammate@example.test",
                    role=OrganizationRole.MEMBER,
                ),
            ),
            _invitation(),
            [
                (OrganizationNotFoundError("missing"), 404),
                (OrganizationAccessError("forbidden"), 403),
                (OrganizationPermissionError("admin required"), 403),
                (OrganizationInvitationError("already member"), 409),
                (OrganizationInvitationEmailError("email down"), 503),
                (ValueError("bad invite"), 400),
            ],
        ),
        (
            "list_api_keys",
            (),
            [_api_key()],
            [
                (OrganizationNotFoundError("missing"), 404),
                (OrganizationAccessError("forbidden"), 403),
                (OrganizationPermissionError("admin required"), 403),
            ],
        ),
        (
            "create_api_key",
            (CreateOrganizationApiKeyPayload(label="manual"),),
            _issued_api_key(),
            [
                (OrganizationNotFoundError("missing"), 404),
                (OrganizationAccessError("forbidden"), 403),
                (OrganizationPermissionError("admin required"), 403),
                (ValueError("bad key"), 400),
            ],
        ),
        (
            "set_api_key_attribution",
            (
                "key_123",
                SetOrganizationApiKeyAttributionPayload(user_id="user_456"),
            ),
            _api_key(),
            [
                (OrganizationApiKeyNotFoundError("missing key"), 404),
                (OrganizationNotFoundError("missing org"), 404),
                (OrganizationAccessError("forbidden"), 403),
                (OrganizationPermissionError("admin required"), 403),
                (ValueError("not a member"), 400),
            ],
        ),
        (
            "revoke_api_key",
            ("key_123",),
            _api_key(),
            [
                (OrganizationApiKeyNotFoundError("missing key"), 404),
                (OrganizationNotFoundError("missing org"), 404),
                (OrganizationAccessError("forbidden"), 403),
                (OrganizationPermissionError("admin required"), 403),
            ],
        ),
        (
            "ensure_managed_cli_key",
            ("org_123", EnsureManagedCliApiKeyPayload(device_name="mac-mini")),
            _issued_api_key(),
            [
                (OrganizationNotFoundError("missing"), 404),
                (OrganizationAccessError("forbidden"), 403),
            ],
        ),
    ],
)
async def test_organization_routes_translate_service_errors(
    view_name: str,
    args: tuple[Any, ...],
    result: Any,
    branches: list[tuple[Exception, int]],
) -> None:
    view = getattr(organization_views, view_name)
    org_context_views = {
        "list_members",
        "update_member_role",
        "invite_member",
        "list_api_keys",
        "create_api_key",
        "set_api_key_attribution",
        "revoke_api_key",
    }
    member_service_views = {"list_members", "update_member_role"}
    service = FakeService(result=result)
    service_keyword = (
        "member_service"
        if view_name in member_service_views
        else "organization_service"
    )
    kwargs: dict[str, Any] = {"session": object(), service_keyword: service}
    if view_name in org_context_views:
        kwargs["org"] = _org_route_auth()
    else:
        kwargs["user_id"] = "user_123"
    response = await view(*args, **kwargs)

    assert response is not None
    assert service.calls

    for exc, status_code in branches:
        error_kwargs: dict[str, Any] = {
            "session": object(),
            service_keyword: FakeService(exc=exc),
        }
        if view_name in org_context_views:
            error_kwargs["org"] = _org_route_auth()
        else:
            error_kwargs["user_id"] = "user_123"
        await _assert_http_exception(
            view(*args, **error_kwargs),
            status_code,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("view_name", "args", "error", "expected_detail"),
    [
        (
            "list_members",
            (),
            OrganizationNotFoundError("internal organization org_secret"),
            "This organization is no longer available.",
        ),
        (
            "list_members",
            (),
            OrganizationAccessError("internal user usr_secret"),
            "You don't have permission to view this organization's members.",
        ),
        (
            "update_member_role",
            (
                "user_123",
                UpdateOrganizationMemberRolePayload(
                    role=OrganizationRole.ADMIN,
                    expected_role=OrganizationRole.MEMBER,
                ),
            ),
            OrganizationMemberNotFoundError("internal member usr_secret"),
            "This organization or member is no longer available.",
        ),
        (
            "update_member_role",
            (
                "user_123",
                UpdateOrganizationMemberRolePayload(
                    role=OrganizationRole.ADMIN,
                    expected_role=OrganizationRole.MEMBER,
                ),
            ),
            OrganizationPermissionError("internal actor usr_secret"),
            "You don't have permission to change this member's role.",
        ),
        (
            "update_member_role",
            (
                "user_123",
                UpdateOrganizationMemberRolePayload(
                    role=OrganizationRole.ADMIN,
                    expected_role=OrganizationRole.MEMBER,
                ),
            ),
            OrganizationMemberRoleConflictError("internal role state"),
            (
                "This role change is no longer allowed. "
                "Review the latest roles and try again."
            ),
        ),
    ],
)
async def test_member_routes_hide_internal_service_error_details(
    view_name: str,
    args: tuple[Any, ...],
    error: Exception,
    expected_detail: str,
) -> None:
    view = getattr(organization_views, view_name)

    with pytest.raises(HTTPException) as exc_info:
        await view(
            *args,
            session=object(),
            org=_org_route_auth(),
            member_service=FakeService(exc=error),
        )

    assert exc_info.value.detail == expected_detail
    assert "internal" not in exc_info.value.detail


@pytest.mark.asyncio
async def test_billing_credit_purchase_config_route() -> None:
    billing_service = billing_views.BillingService(
        stripe_client=None,
        web_app_url="https://app.dari.test",
    )

    response = await billing_views.get_credit_purchase_config(
        billing_service=billing_service,
    )

    assert response.minimum_amount_usd == Decimal("5.00")
    assert response.maximum_amount_usd == Decimal("500.00")
    assert response.monthly_subscription_credit_usd == Decimal("20.00")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("view_name", "args", "result", "branches"),
    [
        (
            "create_credit_checkout_session",
            ("org_123", CreateCreditCheckoutSessionPayload(amount_usd=Decimal("10"))),
            CreatedCheckoutSession(id="cs_123", url="https://checkout.test/cs_123"),
            [
                (OrganizationNotFoundError("missing"), 404),
                (OrganizationAccessError("forbidden"), 403),
                (ValueError("too small"), 400),
                (RuntimeError("stripe down"), 503),
            ],
        ),
        (
            "create_subscription_checkout_session",
            ("org_123",),
            CreatedCheckoutSession(id="cs_sub_123", url="https://checkout.test/sub"),
            [
                (OrganizationNotFoundError("missing"), 404),
                (OrganizationAccessError("forbidden"), 403),
                (RuntimeError("stripe down"), 503),
            ],
        ),
        (
            "cancel_subscription",
            ("org_123",),
            StripeSubscription(
                id="sub_123",
                status="active",
                cancel_at_period_end=True,
                current_period_end=NOW,
            ),
            [
                (OrganizationNotFoundError("missing"), 404),
                (OrganizationAccessError("forbidden"), 403),
                (ValueError("no subscription"), 400),
                (RuntimeError("stripe down"), 503),
            ],
        ),
        (
            "resume_subscription",
            ("org_123",),
            StripeSubscription(
                id="sub_123",
                status="active",
                cancel_at_period_end=False,
                current_period_end=NOW,
            ),
            [
                (OrganizationNotFoundError("missing"), 404),
                (OrganizationAccessError("forbidden"), 403),
                (ValueError("no subscription"), 400),
                (RuntimeError("stripe down"), 503),
            ],
        ),
    ],
)
async def test_billing_routes_translate_service_errors(
    view_name: str,
    args: tuple[Any, ...],
    result: Any,
    branches: list[tuple[Exception, int]],
) -> None:
    view = getattr(billing_views, view_name)
    response = await view(
        *args,
        session=object(),
        user_id="user_123",
        organization_service=FakeService(),
        billing_service=FakeService(result=result),
    )

    assert response is not None

    for exc, status_code in branches:
        billing_service = FakeService(result=result)
        org_service = FakeService(exc=exc)
        if isinstance(exc, (ValueError, RuntimeError)):
            org_service = FakeService()
            billing_service = FakeService(exc=exc)

        await _assert_http_exception(
            view(
                *args,
                session=object(),
                user_id="user_123",
                organization_service=org_service,
                billing_service=billing_service,
            ),
            status_code,
        )


@pytest.mark.asyncio
async def test_stripe_webhook_route_translates_request_errors() -> None:
    await _assert_http_exception(
        billing_views.stripe_webhook(
            FakeRequest(b"{}"),
            stripe_signature=None,
            session=object(),
            billing_service=FakeService(result=True),
        ),
        400,
    )

    for exc, status_code in (
        (ValueError("bad signature"), 400),
        (RuntimeError("stripe down"), 503),
    ):
        await _assert_http_exception(
            billing_views.stripe_webhook(
                FakeRequest(b"{}"),
                stripe_signature="sig_123",
                session=object(),
                billing_service=FakeService(exc=exc),
            ),
            status_code,
        )
