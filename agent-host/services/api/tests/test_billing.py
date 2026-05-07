"""Integration tests for Stripe-backed credit purchase routes."""

from __future__ import annotations

import asyncio
from decimal import Decimal
import json

from sqlalchemy import select

import pytest

from agent_host.application import (
    BillingService,
    CreatedCheckoutSession,
    StripeSdkCheckoutClient,
)
from agent_host.db import OrganizationCreditGrant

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
        "organization_id": "org_123",
        "credit_amount_usd": "42.00",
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


def _billing(fake: FakeStripeClient) -> BillingService:
    return BillingService(
        stripe_client=fake,
        web_app_url="https://app.dari.test",
    )


async def _load_stripe_grants(
    app, organization_id: str
) -> list[OrganizationCreditGrant]:  # noqa: ANN001
    async with app.state.db_session_factory() as session:
        rows = await session.scalars(
            select(OrganizationCreditGrant).where(
                OrganizationCreditGrant.organization_id == organization_id,
                OrganizationCreditGrant.source_type == "stripe_checkout_session",
            )
        )
        return list(rows)
