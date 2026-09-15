from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
import inspect
from typing import Any

from fastapi import HTTPException, Response
import pytest

from agent_host.application import (
    CostSummary,
    LlmCostBreakdown,
    OrganizationAccessError,
    OrganizationCredentialNotFoundError,
    OrganizationNotFoundError,
    OrganizationPermissionError,
)
from agent_host.contracts import (
    CompleteSubscriptionOAuthPayload,
    CreateProviderCredentialPayload,
    OrganizationCredentialSummary,
    StartSubscriptionOAuthPayload,
    SubscriptionOAuthProvider,
    SubscriptionOAuthStart,
    UpsertOrganizationCredentialPayload,
    UpsertOrganizationCredentialResult,
    UpdateProviderCredentialPayload,
)
from agent_host.execution import SubscriptionOAuthProviderError
from app.dependencies import OrganizationRouteAuthContext
from app.routes.v1.costs import views as cost_views
from app.routes.v1.credentials import views as credential_views
from tests.helpers import build_settings


NOW = datetime(2026, 5, 17, tzinfo=UTC)


class FakeService:
    def __init__(self, *, result: Any = None, exc: Exception | None = None) -> None:
        self.result = result
        self.exc = exc

    def __getattr__(self, name: str) -> Any:
        async def method(*args: Any, **kwargs: Any) -> Any:
            if self.exc is not None:
                raise self.exc
            return self.result

        return method


async def _assert_http(coro: Any, status_code: int) -> None:
    with pytest.raises(HTTPException) as exc_info:
        await coro
    assert exc_info.value.status_code == status_code


def _org_route_auth() -> OrganizationRouteAuthContext:
    return OrganizationRouteAuthContext(organization_id="org_123", user_id="user_123")


def _credential() -> OrganizationCredentialSummary:
    return OrganizationCredentialSummary(
        id="cred_123",
        name="FIREWORKS_API_KEY",
        label=None,
        provider=None,
        auth_scheme=None,
        safe_metadata={},
        payload_version=1,
        credential_kind="secret",
        credential_scope="organization",
        owner_user_id=None,
        oauth_provider=None,
        created_by_user_id="user_123",
        updated_by_user_id="user_123",
        created_at=NOW,
        updated_at=NOW,
    )


def _oauth_start() -> SubscriptionOAuthStart:
    return SubscriptionOAuthStart(
        provider=SubscriptionOAuthProvider.OPENAI_CODEX,
        session_token="oauth-session",
        authorization_url="https://auth.example.test",
        expires_at=NOW,
    )


def _cost_summary(scope_id: str) -> CostSummary:
    return CostSummary(
        scope_kind="organization",
        scope_id=scope_id,
        total_cost_usd=Decimal("0.10"),
        event_count=1,
        llm=LlmCostBreakdown(total_cost_usd=Decimal("0.10"), event_count=1),
        cost_by_provider={},
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("view_name", "args", "result", "branches"),
    [
        (
            "list_credentials",
            (),
            [_credential()],
            [
                (OrganizationNotFoundError("missing"), 404),
                (OrganizationAccessError("denied"), 403),
                (OrganizationPermissionError("admin"), 403),
            ],
        ),
        (
            "upsert_credential",
            (
                "FIREWORKS_API_KEY",
                UpsertOrganizationCredentialPayload(value="secret"),
                Response(),
            ),
            UpsertOrganizationCredentialResult(credential=_credential(), created=True),
            [
                (OrganizationNotFoundError("missing"), 404),
                (OrganizationAccessError("denied"), 403),
                (OrganizationPermissionError("admin"), 403),
                (ValueError("bad name"), 400),
            ],
        ),
        (
            "create_provider_credential",
            (
                CreateProviderCredentialPayload.model_validate(
                    {
                        "label": "OpenRouter Production",
                        "provider": "openrouter",
                        "auth": {"type": "api_key", "api_key": "secret"},
                    }
                ),
            ),
            _credential(),
            [
                (OrganizationNotFoundError("missing org"), 404),
                (OrganizationAccessError("denied"), 403),
                (OrganizationPermissionError("admin"), 403),
                (ValueError("bad credential"), 400),
            ],
        ),
        (
            "update_provider_credential",
            (
                "cred_123",
                UpdateProviderCredentialPayload.model_validate(
                    {
                        "label": "Bedrock Production",
                        "auth": {
                            "type": "aws_sigv4",
                            "access_key_id": "AKIAEXAMPLE",
                            "secret_access_key": "secret",
                            "region": "us-east-1",
                        },
                    }
                ),
            ),
            _credential(),
            [
                (OrganizationCredentialNotFoundError("missing cred"), 404),
                (OrganizationNotFoundError("missing org"), 404),
                (OrganizationAccessError("denied"), 403),
                (OrganizationPermissionError("admin"), 403),
                (ValueError("bad credential"), 400),
            ],
        ),
        (
            "delete_provider_credential",
            ("cred_123",),
            _credential(),
            [
                (OrganizationCredentialNotFoundError("missing cred"), 404),
                (OrganizationNotFoundError("missing org"), 404),
                (OrganizationAccessError("denied"), 403),
                (OrganizationPermissionError("admin"), 403),
                (ValueError("bound credential"), 400),
            ],
        ),
        (
            "delete_credential",
            ("FIREWORKS_API_KEY",),
            _credential(),
            [
                (OrganizationCredentialNotFoundError("missing cred"), 404),
                (OrganizationNotFoundError("missing org"), 404),
                (OrganizationAccessError("denied"), 403),
                (OrganizationPermissionError("admin"), 403),
                (ValueError("bad name"), 400),
            ],
        ),
    ],
)
async def test_credential_routes_translate_service_errors(
    view_name: str,
    args: tuple[Any, ...],
    result: Any,
    branches: list[tuple[Exception, int]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def personal_subscriptions_allowed(
        session: object, *, organization_id: str
    ) -> bool:
        return False

    monkeypatch.setattr(
        credential_views,
        "personal_subscriptions_allowed",
        personal_subscriptions_allowed,
    )
    view = getattr(credential_views, view_name)
    settings = (
        {"settings": build_settings()}
        if "settings" in inspect.signature(view).parameters
        else {}
    )
    response = await view(
        *args,
        session=object(),
        org=_org_route_auth(),
        credential_service=FakeService(result=result),
        **settings,
    )
    assert response is not None

    for exc, status_code in branches:
        await _assert_http(
            view(
                *args,
                session=object(),
                org=_org_route_auth(),
                credential_service=FakeService(exc=exc),
                **settings,
            ),
            status_code,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("view_name", "payload", "result"),
    [
        (
            "start_subscription_oauth",
            StartSubscriptionOAuthPayload(
                provider=SubscriptionOAuthProvider.OPENAI_CODEX
            ),
            _oauth_start(),
        ),
        (
            "complete_subscription_oauth",
            CompleteSubscriptionOAuthPayload(
                session_token="oauth-session",
                authorization_response="redirect-url",
            ),
            _credential(),
        ),
    ],
)
async def test_oauth_credential_routes_translate_service_errors(
    view_name: str,
    payload: Any,
    result: Any,
) -> None:
    view = getattr(credential_views, view_name)
    response = await view(
        payload,
        session=object(),
        org=_org_route_auth(),
        oauth_service=FakeService(result=result),
    )
    assert response is not None

    for exc, status_code in (
        (OrganizationNotFoundError("missing"), 404),
        (OrganizationAccessError("denied"), 403),
        (OrganizationPermissionError("admin"), 403),
        (ValueError("bad flow"), 400),
        (SubscriptionOAuthProviderError("provider failed"), 502),
    ):
        await _assert_http(
            view(
                payload,
                session=object(),
                org=_org_route_auth(),
                oauth_service=FakeService(exc=exc),
            ),
            status_code,
        )


@pytest.mark.asyncio
async def test_cost_routes_translate_service_errors() -> None:
    summary = _cost_summary("org_123")
    response = await cost_views.get_organization_cost_summary(
        "org_123",
        principal_id="org_123",
        session=object(),
        cost_event_service=FakeService(result=summary),
    )
    assert response.scope_id == summary.scope_id

    for exc, status_code in (
        (OrganizationAccessError("denied"), 403),
        (OrganizationNotFoundError("missing"), 404),
    ):
        await _assert_http(
            cost_views.get_organization_cost_summary(
                "org_123",
                principal_id="org_123",
                session=object(),
                cost_event_service=FakeService(exc=exc),
            ),
            status_code,
        )
