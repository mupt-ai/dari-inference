"""Integration tests for Stripe-backed credit purchase routes."""

from __future__ import annotations

import asyncio
from decimal import Decimal
import json

from sqlalchemy import select
from datetime import UTC, datetime

import pytest

from agent_host.application import (
    BillingService,
    CanceledSubscription,
    CreatedCheckoutSession,
    StripeSdkCheckoutClient,
)
from agent_host.application.constants import PRO_ORGANIZATION_CONCURRENCY_LIMIT
from agent_host.db import (
    Organization,
    OrganizationBillingSubscription,
    OrganizationCreditGrant,
)

from tests.helpers import build_test_client, install_test_supabase_user


class FakeStripeClient:
    def __init__(self) -> None:
        self.created: list[dict] = []
        self.event: dict | None = None

    def create_checkout_session(self, **kwargs):  # noqa: ANN003, ANN201
        self.created.append(kwargs)
        return CreatedCheckoutSession(
            id="cs_test_123",
            url="https://checkout.stripe.test/pay/cs_test_123",
        )

    def create_subscription_checkout_session(self, **kwargs):  # noqa: ANN003, ANN201
        self.created.append(kwargs)
        return CreatedCheckoutSession(
            id="cs_sub_test_123",
            url="https://checkout.stripe.test/pay/cs_sub_test_123",
        )

    def cancel_subscription(self, **kwargs):  # noqa: ANN003, ANN201
        self.created.append(kwargs)
        return CanceledSubscription(
            id=kwargs["subscription_id"],
            status="active",
            cancel_at_period_end=True,
            current_period_end=datetime(2026, 6, 1, tzinfo=UTC),
        )

    def resume_subscription(self, **kwargs):  # noqa: ANN003, ANN201
        self.created.append(kwargs)
        return CanceledSubscription(
            id=kwargs["subscription_id"],
            status="active",
            cancel_at_period_end=False,
            current_period_end=datetime(2026, 6, 1, tzinfo=UTC),
        )

    def find_active_subscription_for_organization(self, **kwargs):  # noqa: ANN003, ANN201
        self.created.append(kwargs)
        return CanceledSubscription(
            id="sub_test_123",
            status="active",
            cancel_at_period_end=False,
            current_period_end=datetime(2026, 6, 1, tzinfo=UTC),
        )

    def parse_webhook_event(self, *, payload: bytes, signature: str) -> dict:
        assert signature == "test_signature"
        if self.event is not None:
            return self.event
        return json.loads(payload.decode("utf-8"))


def test_stripe_secret_key_requires_webhook_secret() -> None:
    with pytest.raises(ValueError, match="STRIPE_WEBHOOK_SECRET"):
        with build_test_client(stripe_secret_key="sk_test_missing_webhook_secret"):
            pass


def test_stripe_sdk_client_creates_checkout_session(monkeypatch) -> None:
    created: dict | None = None

    def fake_create(**kwargs):  # noqa: ANN003, ANN202
        nonlocal created
        created = kwargs
        return {
            "id": "cs_sdk_123",
            "url": "https://checkout.stripe.test/pay/cs_sdk_123",
        }

    monkeypatch.setattr("stripe.checkout.Session.create", fake_create)

    checkout = StripeSdkCheckoutClient(
        secret_key="sk_test_123",
        webhook_secret="whsec_test_123",
    ).create_checkout_session(
        organization_id="org_123",
        amount_usd=Decimal("42.00"),
        success_url="https://app.dari.test/usage?checkout=success",
        cancel_url="https://app.dari.test/usage?checkout=cancelled",
    )

    assert checkout.id == "cs_sdk_123"
    assert checkout.url == "https://checkout.stripe.test/pay/cs_sdk_123"
    assert created is not None
    assert created["api_key"] == "sk_test_123"
    assert created["mode"] == "payment"
    assert created["line_items"][0]["price_data"]["unit_amount"] == 4200
    assert created["metadata"] == {
        "billing_kind": "credit_purchase",
        "organization_id": "org_123",
        "credit_amount_usd": "42.00",
    }


def test_stripe_sdk_client_creates_subscription_checkout_session(monkeypatch) -> None:
    created: dict | None = None

    def fake_create(**kwargs):  # noqa: ANN003, ANN202
        nonlocal created
        created = kwargs
        return {
            "id": "cs_sub_sdk_123",
            "url": "https://checkout.stripe.test/pay/cs_sub_sdk_123",
        }

    monkeypatch.setattr("stripe.checkout.Session.create", fake_create)

    checkout = StripeSdkCheckoutClient(
        secret_key="sk_test_123",
        webhook_secret="whsec_test_123",
    ).create_subscription_checkout_session(
        organization_id="org_123",
        price_id="price_test_monthly",
        amount_usd=Decimal("200.00"),
        success_url="https://app.dari.test/usage?checkout=subscription_success",
        cancel_url="https://app.dari.test/usage?checkout=subscription_cancelled",
    )

    assert checkout.id == "cs_sub_sdk_123"
    assert checkout.url == "https://checkout.stripe.test/pay/cs_sub_sdk_123"
    assert created is not None
    assert created["api_key"] == "sk_test_123"
    assert created["mode"] == "subscription"
    assert created["line_items"] == [{"price": "price_test_monthly", "quantity": 1}]
    assert created["metadata"] == {
        "billing_kind": "monthly_subscription",
        "organization_id": "org_123",
        "credit_amount_usd": "200.00",
    }
    assert created["subscription_data"] == {"metadata": created["metadata"]}


def test_stripe_sdk_client_resumes_subscription(monkeypatch) -> None:
    updated: dict | None = None

    def fake_modify(subscription_id, **kwargs):  # noqa: ANN001, ANN202
        nonlocal updated
        updated = {"subscription_id": subscription_id, **kwargs}
        return {
            "id": subscription_id,
            "status": "active",
            "cancel_at_period_end": False,
        }

    monkeypatch.setattr("stripe.Subscription.modify", fake_modify)

    resumed = StripeSdkCheckoutClient(
        secret_key="sk_test_123",
        webhook_secret="whsec_test_123",
    ).resume_subscription(subscription_id="sub_test_123")

    assert resumed.id == "sub_test_123"
    assert resumed.status == "active"
    assert resumed.cancel_at_period_end is False
    assert updated == {
        "subscription_id": "sub_test_123",
        "api_key": "sk_test_123",
        "cancel_at_period_end": False,
    }


def test_stripe_sdk_client_parses_webhook_event(monkeypatch) -> None:
    constructed: dict | None = None

    def fake_construct_event(**kwargs):  # noqa: ANN003, ANN202
        nonlocal constructed
        constructed = kwargs
        return {"type": "checkout.session.completed"}

    monkeypatch.setattr("stripe.Webhook.construct_event", fake_construct_event)

    event = StripeSdkCheckoutClient(
        secret_key="sk_test_123",
        webhook_secret="whsec_test_123",
    ).parse_webhook_event(payload=b"{}", signature="test_signature")

    assert event == {"type": "checkout.session.completed"}
    assert constructed == {
        "payload": b"{}",
        "sig_header": "test_signature",
        "secret": "whsec_test_123",
    }


def test_create_credit_checkout_session_for_member() -> None:
    fake = FakeStripeClient()
    with build_test_client(web_app_url="https://app.dari.test") as client:
        client.app.state.billing_service = _billing(fake)
        token = install_test_supabase_user(
            client.app,
            token="header.billing.owner",
            subject="sup_billing_owner",
            email="billing-owner@example.test",
        )
        bootstrap = client.post(
            "/v1/me/bootstrap",
            headers={"Authorization": f"Bearer {token}"},
        )
        organization_id = bootstrap.json()["organizations"][0]["id"]

        response = client.post(
            f"/v1/billing/organizations/{organization_id}/checkout-sessions",
            headers={"Authorization": f"Bearer {token}"},
            json={"amount_usd": "37.50"},
        )

    assert response.status_code == 201
    body = response.json()
    assert body == {
        "checkout_session_id": "cs_test_123",
        "checkout_url": "https://checkout.stripe.test/pay/cs_test_123",
    }
    assert fake.created[0]["organization_id"] == organization_id
    assert fake.created[0]["amount_usd"] == Decimal("37.50")
    assert (
        fake.created[0]["success_url"] == "https://app.dari.test/usage?checkout=success"
    )


def test_create_subscription_checkout_session_for_member() -> None:
    fake = FakeStripeClient()
    with build_test_client(web_app_url="https://app.dari.test") as client:
        client.app.state.billing_service = _billing(fake)
        token = install_test_supabase_user(
            client.app,
            token="header.billing.subscriber",
            subject="sup_billing_subscriber",
            email="billing-subscriber@example.test",
        )
        bootstrap = client.post(
            "/v1/me/bootstrap",
            headers={"Authorization": f"Bearer {token}"},
        )
        organization_id = bootstrap.json()["organizations"][0]["id"]

        response = client.post(
            f"/v1/billing/organizations/{organization_id}/subscription-checkout-sessions",
            headers={"Authorization": f"Bearer {token}"},
        )

    assert response.status_code == 201
    assert response.json() == {
        "checkout_session_id": "cs_sub_test_123",
        "checkout_url": "https://checkout.stripe.test/pay/cs_sub_test_123",
    }
    assert fake.created[0]["organization_id"] == organization_id
    assert fake.created[0]["price_id"] == "price_test_monthly"
    assert fake.created[0]["amount_usd"] == Decimal("200.00")
    assert (
        fake.created[0]["success_url"]
        == "https://app.dari.test/usage?checkout=subscription_success"
    )


def test_stripe_webhook_grants_purchased_credits_idempotently() -> None:
    fake = FakeStripeClient()
    with build_test_client(web_app_url="https://app.dari.test") as client:
        client.app.state.billing_service = _billing(fake)
        token = install_test_supabase_user(
            client.app,
            token="header.billing.webhook",
            subject="sup_billing_webhook",
            email="billing-webhook@example.test",
        )
        bootstrap = client.post(
            "/v1/me/bootstrap",
            headers={"Authorization": f"Bearer {token}"},
        )
        organization_id = bootstrap.json()["organizations"][0]["id"]
        payload = {
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "id": "cs_paid_123",
                    "payment_status": "paid",
                    "metadata": {
                        "billing_kind": "credit_purchase",
                        "organization_id": organization_id,
                        "credit_amount_usd": "25.00",
                    },
                }
            },
        }

        response = client.post(
            "/v1/billing/stripe/webhook",
            headers={"Stripe-Signature": "test_signature"},
            content=json.dumps(payload).encode("utf-8"),
        )
        duplicate = client.post(
            "/v1/billing/stripe/webhook",
            headers={"Stripe-Signature": "test_signature"},
            content=json.dumps(payload).encode("utf-8"),
        )
        grants = asyncio.run(_load_stripe_grants(client.app, organization_id))

    assert response.status_code == 200
    assert response.json() == {"received": True, "credited": True}
    assert duplicate.status_code == 200
    assert duplicate.json() == {"received": True, "credited": False}
    assert len(grants) == 1
    assert grants[0].amount_usd == Decimal("25.0000000000")
    assert grants[0].grant_kind == "purchase"
    assert grants[0].source_id == "cs_paid_123"


def test_subscription_checkout_webhook_grants_initial_invoice_once() -> None:
    fake = FakeStripeClient()
    with build_test_client(web_app_url="https://app.dari.test") as client:
        client.app.state.billing_service = _billing(fake)
        token = install_test_supabase_user(
            client.app,
            token="header.billing.subscription_checkout",
            subject="sup_billing_subscription_checkout",
            email="billing-subscription-checkout@example.test",
        )
        bootstrap = client.post(
            "/v1/me/bootstrap",
            headers={"Authorization": f"Bearer {token}"},
        )
        organization_id = bootstrap.json()["organizations"][0]["id"]
        payload = {
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "id": "cs_sub_paid_123",
                    "invoice": "in_initial_123",
                    "subscription": "sub_test_123",
                    "payment_status": "paid",
                    "metadata": {
                        "billing_kind": "monthly_subscription",
                        "organization_id": organization_id,
                        "credit_amount_usd": "200.00",
                    },
                }
            },
        }

        response = client.post(
            "/v1/billing/stripe/webhook",
            headers={"Stripe-Signature": "test_signature"},
            content=json.dumps(payload).encode("utf-8"),
        )
        duplicate = client.post(
            "/v1/billing/stripe/webhook",
            headers={"Stripe-Signature": "test_signature"},
            content=json.dumps(payload).encode("utf-8"),
        )
        grants = asyncio.run(_load_stripe_grants(client.app, organization_id))
        subscriptions = asyncio.run(
            _load_billing_subscriptions(client.app, organization_id)
        )
        organization = asyncio.run(_load_organization(client.app, organization_id))

    assert response.status_code == 200
    assert response.json() == {"received": True, "credited": True}
    assert duplicate.status_code == 200
    assert duplicate.json() == {"received": True, "credited": False}
    assert len(grants) == 1
    assert grants[0].amount_usd == Decimal("200.0000000000")
    assert grants[0].grant_kind == "subscription"
    assert grants[0].source_type == "stripe_invoice"
    assert grants[0].source_id == "in_initial_123"
    assert len(subscriptions) == 1
    assert subscriptions[0].provider_subscription_id == "sub_test_123"
    assert subscriptions[0].status == "active"
    assert organization is not None
    assert organization.outstanding_message_limit == PRO_ORGANIZATION_CONCURRENCY_LIMIT


def test_subscription_checkout_webhook_ignores_unknown_organization() -> None:
    fake = FakeStripeClient()
    with build_test_client(web_app_url="https://app.dari.test") as client:
        client.app.state.billing_service = _billing(fake)
        payload = {
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "id": "cs_sub_paid_unknown_org",
                    "invoice": "in_initial_unknown_org",
                    "subscription": "sub_unknown_org",
                    "payment_status": "paid",
                    "metadata": {
                        "billing_kind": "monthly_subscription",
                        "organization_id": "org_missing",
                        "credit_amount_usd": "200.00",
                    },
                }
            },
        }

        response = client.post(
            "/v1/billing/stripe/webhook",
            headers={"Stripe-Signature": "test_signature"},
            content=json.dumps(payload).encode("utf-8"),
        )
        subscriptions = asyncio.run(
            _load_billing_subscriptions(client.app, "org_missing")
        )
        grants = asyncio.run(_load_stripe_grants(client.app, "org_missing"))

    assert response.status_code == 200
    assert response.json() == {"received": True, "credited": False}
    assert subscriptions == []
    assert grants == []


def test_cancel_subscription_schedules_cancellation() -> None:
    fake = FakeStripeClient()
    with build_test_client(web_app_url="https://app.dari.test") as client:
        client.app.state.billing_service = _billing(fake)
        token = install_test_supabase_user(
            client.app,
            token="header.billing.cancel",
            subject="sup_billing_cancel",
            email="billing-cancel@example.test",
        )
        bootstrap = client.post(
            "/v1/me/bootstrap",
            headers={"Authorization": f"Bearer {token}"},
        )
        organization_id = bootstrap.json()["organizations"][0]["id"]

        response = client.post(
            f"/v1/billing/organizations/{organization_id}/subscription/cancel",
            headers={"Authorization": f"Bearer {token}"},
        )
        subscriptions = asyncio.run(
            _load_billing_subscriptions(client.app, organization_id)
        )

    assert response.status_code == 200
    assert response.json() == {
        "subscription_id": "sub_test_123",
        "status": "active",
        "cancel_at_period_end": True,
    }
    assert fake.created[-1] == {"subscription_id": "sub_test_123"}
    assert len(subscriptions) == 1
    assert subscriptions[0].provider_subscription_id == "sub_test_123"
    assert subscriptions[0].cancel_at_period_end is True


def test_resume_subscription_restores_scheduled_cancellation() -> None:
    fake = FakeStripeClient()
    with build_test_client(web_app_url="https://app.dari.test") as client:
        client.app.state.billing_service = _billing(fake)
        token = install_test_supabase_user(
            client.app,
            token="header.billing.resume",
            subject="sup_billing_resume",
            email="billing-resume@example.test",
        )
        bootstrap = client.post(
            "/v1/me/bootstrap",
            headers={"Authorization": f"Bearer {token}"},
        )
        organization_id = bootstrap.json()["organizations"][0]["id"]
        asyncio.run(
            _seed_billing_subscription(
                client.app,
                organization_id=organization_id,
                subscription_id="sub_resume_123",
                status="active",
                cancel_at_period_end=True,
            )
        )

        response = client.post(
            f"/v1/billing/organizations/{organization_id}/subscription/resume",
            headers={"Authorization": f"Bearer {token}"},
        )
        subscriptions = asyncio.run(
            _load_billing_subscriptions(client.app, organization_id)
        )

    assert response.status_code == 200
    assert response.json() == {
        "subscription_id": "sub_resume_123",
        "status": "active",
        "cancel_at_period_end": False,
    }
    assert fake.created[-1] == {"subscription_id": "sub_resume_123"}
    assert len(subscriptions) == 1
    assert subscriptions[0].provider_subscription_id == "sub_resume_123"
    assert subscriptions[0].cancel_at_period_end is False


def test_resume_subscription_without_scheduled_cancellation_returns_400() -> None:
    fake = FakeStripeClient()
    with build_test_client(web_app_url="https://app.dari.test") as client:
        client.app.state.billing_service = _billing(fake)
        token = install_test_supabase_user(
            client.app,
            token="header.billing.resume.none",
            subject="sup_billing_resume_none",
            email="billing-resume-none@example.test",
        )
        bootstrap = client.post(
            "/v1/me/bootstrap",
            headers={"Authorization": f"Bearer {token}"},
        )
        organization_id = bootstrap.json()["organizations"][0]["id"]

        response = client.post(
            f"/v1/billing/organizations/{organization_id}/subscription/resume",
            headers={"Authorization": f"Bearer {token}"},
        )

    assert response.status_code == 400
    assert (
        response.json()["detail"]
        == "This organization does not have a scheduled Pro cancellation."
    )


def test_invoice_webhook_does_not_clear_scheduled_cancellation() -> None:
    fake = FakeStripeClient()
    with build_test_client(web_app_url="https://app.dari.test") as client:
        client.app.state.billing_service = _billing(fake)
        token = install_test_supabase_user(
            client.app,
            token="header.billing.invoice_canceling",
            subject="sup_billing_invoice_canceling",
            email="billing-invoice-canceling@example.test",
        )
        bootstrap = client.post(
            "/v1/me/bootstrap",
            headers={"Authorization": f"Bearer {token}"},
        )
        organization_id = bootstrap.json()["organizations"][0]["id"]
        asyncio.run(
            _seed_billing_subscription(
                client.app,
                organization_id=organization_id,
                subscription_id="sub_canceling_123",
                status="active",
                cancel_at_period_end=True,
            )
        )
        payload = {
            "type": "invoice.paid",
            "data": {
                "object": {
                    "id": "in_canceling_123",
                    "subscription": "sub_canceling_123",
                    "parent": {
                        "subscription_details": {
                            "metadata": {
                                "billing_kind": "monthly_subscription",
                                "organization_id": organization_id,
                                "credit_amount_usd": "200.00",
                            }
                        }
                    },
                }
            },
        }

        response = client.post(
            "/v1/billing/stripe/webhook",
            headers={"Stripe-Signature": "test_signature"},
            content=json.dumps(payload).encode("utf-8"),
        )
        subscriptions = asyncio.run(
            _load_billing_subscriptions(client.app, organization_id)
        )

    assert response.status_code == 200
    assert response.json() == {"received": True, "credited": True}
    assert len(subscriptions) == 1
    assert subscriptions[0].cancel_at_period_end is True


def test_stripe_invoice_webhook_grants_subscription_credits_idempotently() -> None:
    fake = FakeStripeClient()
    with build_test_client(web_app_url="https://app.dari.test") as client:
        client.app.state.billing_service = _billing(fake)
        token = install_test_supabase_user(
            client.app,
            token="header.billing.invoice",
            subject="sup_billing_invoice",
            email="billing-invoice@example.test",
        )
        bootstrap = client.post(
            "/v1/me/bootstrap",
            headers={"Authorization": f"Bearer {token}"},
        )
        organization_id = bootstrap.json()["organizations"][0]["id"]
        payload = {
            "type": "invoice.paid",
            "data": {
                "object": {
                    "id": "in_paid_123",
                    "parent": {
                        "subscription_details": {
                            "metadata": {
                                "billing_kind": "monthly_subscription",
                                "organization_id": organization_id,
                                "credit_amount_usd": "200.00",
                            }
                        }
                    },
                }
            },
        }

        response = client.post(
            "/v1/billing/stripe/webhook",
            headers={"Stripe-Signature": "test_signature"},
            content=json.dumps(payload).encode("utf-8"),
        )
        duplicate = client.post(
            "/v1/billing/stripe/webhook",
            headers={"Stripe-Signature": "test_signature"},
            content=json.dumps(payload).encode("utf-8"),
        )
        grants = asyncio.run(_load_stripe_grants(client.app, organization_id))
        organization = asyncio.run(_load_organization(client.app, organization_id))

    assert response.status_code == 200
    assert response.json() == {"received": True, "credited": True}
    assert duplicate.status_code == 200
    assert duplicate.json() == {"received": True, "credited": False}
    assert len(grants) == 1
    assert grants[0].amount_usd == Decimal("200.0000000000")
    assert grants[0].grant_kind == "subscription"
    assert grants[0].source_type == "stripe_invoice"
    assert grants[0].source_id == "in_paid_123"
    assert organization is not None
    assert organization.outstanding_message_limit == PRO_ORGANIZATION_CONCURRENCY_LIMIT


def _billing(fake: FakeStripeClient) -> BillingService:
    return BillingService(
        stripe_client=fake,
        web_app_url="https://app.dari.test",
        monthly_subscription_price_id="price_test_monthly",
    )


async def _seed_billing_subscription(
    app,  # noqa: ANN001
    *,
    organization_id: str,
    subscription_id: str,
    status: str,
    cancel_at_period_end: bool,
) -> None:
    async with app.state.db_session_factory() as session:
        session.add(
            OrganizationBillingSubscription(
                id=f"obs_{subscription_id}",
                organization_id=organization_id,
                provider="stripe",
                provider_subscription_id=subscription_id,
                status=status,
                cancel_at_period_end=cancel_at_period_end,
            )
        )
        await session.commit()


async def _load_stripe_grants(
    app, organization_id: str
) -> list[OrganizationCreditGrant]:  # noqa: ANN001
    async with app.state.db_session_factory() as session:
        rows = await session.scalars(
            select(OrganizationCreditGrant).where(
                OrganizationCreditGrant.organization_id == organization_id,
                OrganizationCreditGrant.source_type.in_(
                    ["stripe_checkout_session", "stripe_invoice"]
                ),
            )
        )
        return list(rows)


async def _load_billing_subscriptions(
    app, organization_id: str
) -> list[OrganizationBillingSubscription]:  # noqa: ANN001
    async with app.state.db_session_factory() as session:
        rows = await session.scalars(
            select(OrganizationBillingSubscription).where(
                OrganizationBillingSubscription.organization_id == organization_id,
            )
        )
        return list(rows)


async def _load_organization(app, organization_id: str) -> Organization | None:  # noqa: ANN001
    async with app.state.db_session_factory() as session:
        return await session.get(Organization, organization_id)
