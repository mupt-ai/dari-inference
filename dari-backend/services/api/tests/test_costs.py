"""Integration tests for cost-summary endpoints."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select

from agent_host.db import (
    CostEvent,
    OrganizationBillingSubscription,
    OrganizationCreditGrant,
)

from tests.helpers import build_test_client, install_test_supabase_user


def test_get_organization_cost_summary_aggregates_rows() -> None:
    with build_test_client() as client:
        org_a, _ = _seed_org_with_costs(
            client.app,
            api_key="test-api-key-a",
            cost_rows=[
                _llm_row(total=Decimal("0.001"), input_tokens=10, output_tokens=5),
                _llm_row(total=Decimal("0.002"), input_tokens=20, output_tokens=7),
            ],
        )

        response = client.get(
            f"/v1/costs/organizations/{org_a}",
            headers={"Authorization": "Bearer test-api-key-a"},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["scope_kind"] == "organization"
    assert body["scope_id"] == org_a
    assert body["event_count"] == 2
    assert Decimal(body["total_cost_usd"]) == Decimal("0.003")
    assert body["llm"]["event_count"] == 2
    assert Decimal(body["llm"]["total_cost_usd"]) == Decimal("0.003")
    assert body["llm"]["input_tokens"] == 30
    assert body["llm"]["cached_input_tokens"] == 0
    assert body["llm"]["reasoning_tokens"] == 0
    assert body["llm"]["output_tokens"] == 12
    assert Decimal(body["cost_by_provider"]["fireworks"]) == Decimal("0.003")
    assert Decimal(body["credit_granted_usd"]) == Decimal("10.0000000000")
    assert Decimal(body["credit_used_usd"]) == Decimal("0.003")
    assert Decimal(body["credit_remaining_usd"]) == Decimal("9.9970000000")
    assert body["credit_exhausted"] is False
    assert body["next_credit_expiration_at"] is not None
    assert body["billing_plan"] == "free"


def test_get_organization_cost_summary_rejects_other_orgs() -> None:
    with build_test_client() as client:
        org_a, _ = _seed_org_with_costs(
            client.app,
            api_key="test-api-key-a",
            cost_rows=[],
        )
        _seed_org_with_costs(
            client.app,
            api_key="test-api-key-b",
            cost_rows=[],
        )
        response = client.get(
            f"/v1/costs/organizations/{org_a}",
            headers={"Authorization": "Bearer test-api-key-b"},
        )
    assert response.status_code == 403


def test_get_organization_usage_allows_member_jwt() -> None:
    with build_test_client() as client:
        user_token = install_test_supabase_user(
            client.app,
            token="header.owner.usage",
            subject="sup_owner_usage",
            email="usage-owner@gmail.com",
            display_name="Usage Owner",
        )
        bootstrap = client.post(
            "/v1/me/bootstrap",
            headers={"Authorization": f"Bearer {user_token}"},
        )
        assert bootstrap.status_code == 200
        organization_id = bootstrap.json()["organizations"][0]["id"]
        _seed_org_only_cost(
            client.app,
            organization_id=organization_id,
            total=Decimal("0.25"),
        )

        response = client.get(
            f"/v1/organizations/{organization_id}/usage",
            headers={"Authorization": f"Bearer {user_token}"},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["scope_kind"] == "organization"
    assert body["scope_id"] == organization_id
    assert Decimal(body["total_cost_usd"]) == Decimal("0.2500000000")
    assert Decimal(body["credit_granted_usd"]) == Decimal("0")
    assert Decimal(body["credit_used_usd"]) == Decimal("0.2500000000")
    assert Decimal(body["credit_remaining_usd"]) == Decimal("0")
    assert body["credit_exhausted"] is True
    assert body["billing_plan"] == "free"


def test_get_organization_usage_reports_pro_for_active_subscription() -> None:
    with build_test_client() as client:
        user_token = install_test_supabase_user(
            client.app,
            token="header.owner.pro_usage",
            subject="sup_owner_pro_usage",
            email="usage-pro-owner@example.test",
            display_name="Usage Pro Owner",
        )
        bootstrap = client.post(
            "/v1/me/bootstrap",
            headers={"Authorization": f"Bearer {user_token}"},
        )
        assert bootstrap.status_code == 200
        organization_id = bootstrap.json()["organizations"][0]["id"]
        _replace_credit_grants_for_test(
            client.app,
            organization_id=organization_id,
            grants=[
                {
                    "id": "ocg_subscription_usage_test",
                    "amount_usd": Decimal("200.00"),
                    "grant_kind": "subscription",
                    "source_type": "stripe_invoice",
                    "source_id": "in_usage_test",
                    "expires_at": None,
                    "deleted_at": None,
                },
            ],
        )
        _seed_billing_subscription(
            client.app,
            organization_id=organization_id,
            status="active",
            cancel_at_period_end=False,
        )

        response = client.get(
            f"/v1/organizations/{organization_id}/usage",
            headers={"Authorization": f"Bearer {user_token}"},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["billing_plan"] == "pro"
    assert body["billing_plan_complimentary"] is False
    assert Decimal(body["credit_granted_usd"]) == Decimal("200.0000000000")


def test_get_organization_usage_reports_complimentary_pro() -> None:
    with build_test_client() as client:
        user_token = install_test_supabase_user(
            client.app,
            token="header.owner.comp_usage",
            subject="sup_owner_comp_usage",
            email="usage-comp-owner@example.test",
            display_name="Usage Comp Owner",
        )
        bootstrap = client.post(
            "/v1/me/bootstrap",
            headers={"Authorization": f"Bearer {user_token}"},
        )
        assert bootstrap.status_code == 200
        organization_id = bootstrap.json()["organizations"][0]["id"]
        _seed_billing_subscription(
            client.app,
            organization_id=organization_id,
            status="active",
            cancel_at_period_end=False,
            complimentary=True,
        )

        response = client.get(
            f"/v1/organizations/{organization_id}/usage",
            headers={"Authorization": f"Bearer {user_token}"},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["billing_plan"] == "pro"
    assert body["billing_plan_complimentary"] is True


def test_get_organization_usage_reports_free_after_subscription_deleted() -> None:
    with build_test_client() as client:
        user_token = install_test_supabase_user(
            client.app,
            token="header.owner.deleted_pro_usage",
            subject="sup_owner_deleted_pro_usage",
            email="usage-deleted-pro-owner@example.test",
            display_name="Usage Deleted Pro Owner",
        )
        bootstrap = client.post(
            "/v1/me/bootstrap",
            headers={"Authorization": f"Bearer {user_token}"},
        )
        assert bootstrap.status_code == 200
        organization_id = bootstrap.json()["organizations"][0]["id"]
        _replace_credit_grants_for_test(
            client.app,
            organization_id=organization_id,
            grants=[
                {
                    "id": "ocg_deleted_subscription_usage_test",
                    "amount_usd": Decimal("200.00"),
                    "grant_kind": "subscription",
                    "source_type": "stripe_invoice",
                    "source_id": "in_deleted_usage_test",
                    "expires_at": None,
                    "deleted_at": None,
                },
            ],
        )

        response = client.get(
            f"/v1/organizations/{organization_id}/usage",
            headers={"Authorization": f"Bearer {user_token}"},
        )

    assert response.status_code == 200
    assert response.json()["billing_plan"] == "free"


def test_get_organization_usage_ignores_expired_and_deleted_grants() -> None:
    with build_test_client() as client:
        org_id, _ = _seed_org_with_costs(
            client.app,
            api_key="test-api-key-expired-grants",
            cost_rows=[
                _llm_row(total=Decimal("0.50"), input_tokens=1, output_tokens=1)
            ],
        )
        _replace_credit_grants_for_test(
            client.app,
            organization_id=org_id,
            grants=[
                {
                    "id": "ocg_active_usage_test",
                    "amount_usd": Decimal("2.00"),
                    "expires_at": datetime.now(tz=UTC) + timedelta(days=2),
                    "deleted_at": None,
                },
                {
                    "id": "ocg_expired_usage_test",
                    "amount_usd": Decimal("99.00"),
                    "expires_at": datetime.now(tz=UTC) - timedelta(days=1),
                    "deleted_at": None,
                },
                {
                    "id": "ocg_deleted_usage_test",
                    "amount_usd": Decimal("99.00"),
                    "expires_at": None,
                    "deleted_at": datetime.now(tz=UTC),
                },
            ],
        )

        response = client.get(
            f"/v1/costs/organizations/{org_id}",
            headers={"Authorization": "Bearer test-api-key-expired-grants"},
        )

    assert response.status_code == 200
    body = response.json()
    assert Decimal(body["credit_granted_usd"]) == Decimal("2.0000000000")
    assert Decimal(body["credit_used_usd"]) == Decimal("0.5000000000")
    assert Decimal(body["credit_remaining_usd"]) == Decimal("1.5000000000")
    assert body["next_credit_expiration_at"] is not None


def _llm_row(
    *,
    total: Decimal,
    input_tokens: int,
    output_tokens: int,
) -> dict[str, object]:
    return {
        "event_kind": "llm_call",
        "provider": "fireworks",
        "managed": True,
        "model": "openai/gpt-4o-mini",
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_cost_usd": total,
    }


def _seed_org_with_costs(
    app,
    *,
    api_key: str,
    cost_rows: list[dict[str, object]],
) -> tuple[str, dict[str, str]]:
    """Seed an org and insert cost_events rows inline."""

    async def seed() -> tuple[str, dict[str, str]]:
        session_factory = app.state.db_session_factory
        organization_service = app.state.organization_service
        async with session_factory() as session:
            auth_context = await organization_service.ensure_test_api_key(
                session,
                plaintext_key=api_key,
            )
            organization_id = auth_context.organization_id

            for idx, row in enumerate(cost_rows):
                session.add(
                    CostEvent(
                        id=f"cost_{api_key.replace('-', '_')}_{idx}",
                        organization_id=organization_id,
                        event_kind=row["event_kind"],
                        provider=row["provider"],
                        managed=row["managed"],
                        model=row.get("model"),
                        input_tokens=row.get("input_tokens"),
                        output_tokens=row.get("output_tokens"),
                        duration_ms=row.get("duration_ms"),
                        total_cost_usd=row["total_cost_usd"],
                    )
                )
            await session.commit()

            return organization_id, {}

    return asyncio.run(seed())


def _seed_org_only_cost(app, *, organization_id: str, total: Decimal) -> None:
    async def seed() -> None:
        session_factory = app.state.db_session_factory
        async with session_factory() as session:
            session.add(
                CostEvent(
                    id=f"cost_usage_{organization_id}",
                    organization_id=organization_id,
                    event_kind="llm_call",
                    provider="fireworks",
                    managed=True,
                    total_cost_usd=total,
                )
            )
            await session.commit()

    asyncio.run(seed())


def _seed_billing_subscription(
    app,
    *,
    organization_id: str,
    status: str,
    cancel_at_period_end: bool,
    complimentary: bool = False,
) -> None:
    async def seed() -> None:
        session_factory = app.state.db_session_factory
        async with session_factory() as session:
            session.add(
                OrganizationBillingSubscription(
                    id=f"obs_{organization_id}",
                    organization_id=organization_id,
                    provider="stripe",
                    provider_subscription_id=f"sub_{organization_id}",
                    status=status,
                    cancel_at_period_end=cancel_at_period_end,
                    complimentary=complimentary,
                )
            )
            await session.commit()

    asyncio.run(seed())


def _replace_credit_grants_for_test(
    app,
    *,
    organization_id: str,
    grants: list[dict[str, object]],
) -> None:
    async def replace() -> None:
        session_factory = app.state.db_session_factory
        async with session_factory() as session:
            existing = (
                await session.execute(
                    select(OrganizationCreditGrant).where(
                        OrganizationCreditGrant.organization_id == organization_id
                    )
                )
            ).scalars()
            for grant in existing:
                await session.delete(grant)
            for grant in grants:
                session.add(
                    OrganizationCreditGrant(
                        id=grant["id"],
                        organization_id=organization_id,
                        amount_usd=grant["amount_usd"],
                        grant_kind=str(grant.get("grant_kind", "trial")),
                        source_type=str(grant.get("source_type", "system")),
                        source_id=str(grant.get("source_id", "test")),
                        note=None,
                        created_by_user_id=None,
                        expires_at=grant["expires_at"],
                        deleted_at=grant["deleted_at"],
                    )
                )
            await session.commit()

    asyncio.run(replace())


def test_get_organization_usage_shows_zero_credit_for_new_user() -> None:
    with build_test_client() as client:
        user_token = install_test_supabase_user(
            client.app,
            token="header.owner.unverified",
            subject="sup_owner_unverified",
            email="unverified-owner@gmail.com",
            display_name="Unverified Owner",
        )
        bootstrap = client.post(
            "/v1/me/bootstrap",
            headers={"Authorization": f"Bearer {user_token}"},
        )
        assert bootstrap.status_code == 200
        organization_id = bootstrap.json()["organizations"][0]["id"]

        response = client.get(
            f"/v1/organizations/{organization_id}/usage",
            headers={"Authorization": f"Bearer {user_token}"},
        )

    assert response.status_code == 200
    body = response.json()
    assert Decimal(body["credit_granted_usd"]) == Decimal("0")
    assert body["credit_exhausted"] is True
