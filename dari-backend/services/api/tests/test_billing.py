"""Integration tests for Stripe-backed credit purchase routes."""

from __future__ import annotations

import asyncio
from decimal import Decimal
import json
from types import SimpleNamespace

from sqlalchemy import select
from datetime import UTC, datetime

import pytest
import stripe
from sqlalchemy.exc import IntegrityError

from agent_host.application import (
    BillingService,
    StripeSubscription,
    CreatedCheckoutSession,
    StripeSdkCheckoutClient,
)
from agent_host.application.billing import (
    MAXIMUM_CREDIT_PURCHASE_USD,
    MINIMUM_CREDIT_PURCHASE_USD,
    MONTHLY_SUBSCRIPTION_CREDIT_USD,
    _grant_credit_once,
    _is_duplicate_credit_source_error,
    _nested_dict,
    _subscription_invoice_metadata,
    _subscription_invoice_subscription_id,
    _upsert_billing_subscription,
    normalize_credit_purchase_amount,
    normalize_subscription_credit_amount,
)
from agent_host.application.stripe_client import (
    _decode_stripe_subscription,
    _stripe_value,
    datetime_from_unix,
)
from agent_host.db import (
    Organization,
    OrganizationBillingSubscription,
    OrganizationCreditGrant,
)

from tests.helpers import build_test_client, install_test_supabase_user


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class FakeStripeClient:
    def __init__(self) -> None:
        self.created: list[dict] = []
        self.event: dict | None = None
        # Subscriptions Stripe would report as complimentary from their metadata.
        self.complimentary_ids: set[str] = set()
        self.active_subscription: StripeSubscription | None = StripeSubscription(
            id="sub_test_123",
            status="active",
            cancel_at_period_end=False,
            current_period_end=datetime(2026, 6, 1, tzinfo=UTC),
        )
        self.revoke_status = "canceled"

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
        return StripeSubscription(
            id=kwargs["subscription_id"],
            status="active",
            cancel_at_period_end=True,
            current_period_end=datetime(2026, 6, 1, tzinfo=UTC),
            complimentary=kwargs["subscription_id"] in self.complimentary_ids,
        )

    def resume_subscription(self, **kwargs):  # noqa: ANN003, ANN201
        self.created.append(kwargs)
        return StripeSubscription(
            id=kwargs["subscription_id"],
            status="active",
            cancel_at_period_end=False,
            current_period_end=datetime(2026, 6, 1, tzinfo=UTC),
        )

    def find_active_subscription_for_organization(self, **kwargs):  # noqa: ANN003, ANN201
        self.created.append(kwargs)
        return self.active_subscription

    def apply_complimentary_coupon(self, **kwargs):  # noqa: ANN003, ANN201
        self.created.append(kwargs)
        return StripeSubscription(
            id=kwargs["subscription_id"],
            status="active",
            cancel_at_period_end=False,
            current_period_end=datetime(2026, 6, 1, tzinfo=UTC),
            complimentary=True,
        )

    def create_complimentary_subscription(self, **kwargs):  # noqa: ANN003, ANN201
        self.created.append(kwargs)
        return StripeSubscription(
            id="sub_comp_123",
            status="active",
            cancel_at_period_end=False,
            current_period_end=datetime(2026, 6, 1, tzinfo=UTC),
            complimentary=True,
        )

    def revoke_complimentary_subscription(self, **kwargs):  # noqa: ANN003, ANN201
        self.created.append(kwargs)
        # A cancelled comp-created subscription keeps its marker; a card-backed
        # one has it cleared.
        return StripeSubscription(
            id=kwargs["subscription_id"],
            status=self.revoke_status,
            cancel_at_period_end=False,
            current_period_end=datetime(2026, 6, 1, tzinfo=UTC),
            complimentary=self.revoke_status == "canceled",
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
    with pytest.raises(ValueError, match="STRIPE_WEBHOOK_SECRET"):
        StripeSdkCheckoutClient(secret_key="sk_test_123", webhook_secret="")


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


def test_stripe_sdk_client_cancels_subscription(monkeypatch) -> None:
    updated: dict | None = None

    def fake_modify(subscription_id, **kwargs):  # noqa: ANN001, ANN202
        nonlocal updated
        updated = {"subscription_id": subscription_id, **kwargs}
        return {
            "id": subscription_id,
            "status": "active",
            "cancel_at_period_end": True,
            "current_period_end": 1_800_000_000,
        }

    monkeypatch.setattr("stripe.Subscription.modify", fake_modify)

    canceled = StripeSdkCheckoutClient(
        secret_key="sk_test_123",
        webhook_secret="whsec_test_123",
    ).cancel_subscription(subscription_id="sub_test_123")

    assert canceled.id == "sub_test_123"
    assert canceled.cancel_at_period_end is True
    assert canceled.current_period_end == datetime.fromtimestamp(1_800_000_000, tz=UTC)
    assert updated == {
        "subscription_id": "sub_test_123",
        "api_key": "sk_test_123",
        "cancel_at_period_end": True,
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


def test_stripe_sdk_client_raises_on_stripe_errors(monkeypatch) -> None:
    client = StripeSdkCheckoutClient(
        secret_key="sk_test_123",
        webhook_secret="whsec_test_123",
    )

    monkeypatch.setattr(
        "stripe.checkout.Session.create",
        lambda **kwargs: (_ for _ in ()).throw(stripe.StripeError("checkout down")),
    )
    with pytest.raises(RuntimeError, match="Checkout session creation failed"):
        client.create_checkout_session(
            organization_id="org_123",
            amount_usd=Decimal("10.00"),
            success_url="https://app.test/success",
            cancel_url="https://app.test/cancel",
        )
    with pytest.raises(RuntimeError, match="subscription Checkout"):
        client.create_subscription_checkout_session(
            organization_id="org_123",
            price_id="price_123",
            amount_usd=Decimal("200.00"),
            success_url="https://app.test/success",
            cancel_url="https://app.test/cancel",
        )

    monkeypatch.setattr(
        "stripe.Subscription.modify",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            stripe.StripeError("modify down")
        ),
    )
    with pytest.raises(RuntimeError, match="cancellation failed"):
        client.cancel_subscription(subscription_id="sub_123")
    with pytest.raises(RuntimeError, match="resume failed"):
        client.resume_subscription(subscription_id="sub_123")

    monkeypatch.setattr(
        "stripe.Subscription.search",
        lambda **kwargs: (_ for _ in ()).throw(stripe.StripeError("search down")),
    )
    with pytest.raises(RuntimeError, match="lookup failed"):
        client.find_active_subscription_for_organization(organization_id="org_123")


def test_stripe_sdk_client_validates_stripe_response_shapes(monkeypatch) -> None:
    client = StripeSdkCheckoutClient(
        secret_key="sk_test_123",
        webhook_secret="whsec_test_123",
    )

    monkeypatch.setattr("stripe.checkout.Session.create", lambda **kwargs: {"id": 123})
    with pytest.raises(RuntimeError, match="missing id or url"):
        client.create_checkout_session(
            organization_id="org_123",
            amount_usd=Decimal("10.00"),
            success_url="https://app.test/success",
            cancel_url="https://app.test/cancel",
        )

    monkeypatch.setattr(
        "stripe.checkout.Session.create",
        lambda **kwargs: {"id": "cs_123", "url": None},
    )
    with pytest.raises(RuntimeError, match="missing id or url"):
        client.create_subscription_checkout_session(
            organization_id="org_123",
            price_id="price_123",
            amount_usd=Decimal("200.00"),
            success_url="https://app.test/success",
            cancel_url="https://app.test/cancel",
        )

    monkeypatch.setattr("stripe.Subscription.search", lambda **kwargs: {"data": []})
    assert (
        client.find_active_subscription_for_organization(organization_id="org_123")
        is None
    )
    monkeypatch.setattr(
        "stripe.Subscription.search",
        lambda **kwargs: {
            "data": [
                {
                    "id": "sub_123",
                    "status": "active",
                    "cancel_at_period_end": True,
                    "current_period_end": 1_800_000_000,
                }
            ]
        },
    )
    found = client.find_active_subscription_for_organization(organization_id="org_123")
    assert found == StripeSubscription(
        id="sub_123",
        status="active",
        cancel_at_period_end=True,
        current_period_end=datetime.fromtimestamp(1_800_000_000, tz=UTC),
    )


def test_stripe_sdk_client_parses_webhook_object_variants(monkeypatch) -> None:
    class RecursiveEvent:
        def to_dict_recursive(self) -> dict:
            return {"type": "invoice.paid"}

    client = StripeSdkCheckoutClient(
        secret_key="sk_test_123",
        webhook_secret="whsec_test_123",
    )
    monkeypatch.setattr(
        "stripe.Webhook.construct_event", lambda **kwargs: RecursiveEvent()
    )
    assert client.parse_webhook_event(payload=b"{}", signature="sig") == {
        "type": "invoice.paid"
    }

    monkeypatch.setattr(
        "stripe.Webhook.construct_event", lambda **kwargs: [("type", "x")]
    )
    assert client.parse_webhook_event(payload=b"{}", signature="sig") == {"type": "x"}

    monkeypatch.setattr("stripe.Webhook.construct_event", lambda **kwargs: "bad")
    with pytest.raises(ValueError, match="dictionary update sequence"):
        client.parse_webhook_event(payload=b"{}", signature="sig")

    class NonDictRecursiveEvent:
        def to_dict_recursive(self) -> list:
            return []

    monkeypatch.setattr(
        "stripe.Webhook.construct_event", lambda **kwargs: NonDictRecursiveEvent()
    )
    with pytest.raises(ValueError, match="JSON object"):
        client.parse_webhook_event(payload=b"{}", signature="sig")

    monkeypatch.setattr(
        "stripe.Webhook.construct_event",
        lambda **kwargs: (_ for _ in ()).throw(ValueError("bad signature")),
    )
    with pytest.raises(ValueError, match="bad signature"):
        client.parse_webhook_event(payload=b"{}", signature="sig")


def test_billing_service_config_errors_and_properties() -> None:
    unconfigured = BillingService(stripe_client=None, web_app_url="https://app.test")
    assert unconfigured.minimum_purchase_usd == MINIMUM_CREDIT_PURCHASE_USD
    assert unconfigured.maximum_purchase_usd == MAXIMUM_CREDIT_PURCHASE_USD
    assert (
        unconfigured.monthly_subscription_credit_usd == MONTHLY_SUBSCRIPTION_CREDIT_USD
    )

    with pytest.raises(RuntimeError, match="Stripe billing is not configured"):
        asyncio.run(
            unconfigured.create_checkout_session(
                organization_id="org_123",
                amount_usd=Decimal("10.00"),
            )
        )
    with pytest.raises(RuntimeError, match="Stripe billing is not configured"):
        asyncio.run(
            unconfigured.create_subscription_checkout_session(
                object(), organization_id="org_123"
            )
        )
    with pytest.raises(RuntimeError, match="Stripe billing is not configured"):
        asyncio.run(
            unconfigured.handle_stripe_webhook(object(), payload=b"{}", signature="sig")
        )
    with pytest.raises(RuntimeError, match="Stripe billing is not configured"):
        asyncio.run(
            unconfigured.cancel_subscription(object(), organization_id="org_123")
        )
    with pytest.raises(RuntimeError, match="Stripe billing is not configured"):
        asyncio.run(
            unconfigured.resume_subscription(object(), organization_id="org_123")
        )

    no_web_url = BillingService(stripe_client=FakeStripeClient(), web_app_url=None)
    with pytest.raises(RuntimeError, match="DARI_WEB_APP_URL"):
        asyncio.run(
            no_web_url.create_checkout_session(
                organization_id="org_123",
                amount_usd=Decimal("10.00"),
            )
        )
    with pytest.raises(RuntimeError, match="DARI_WEB_APP_URL"):
        asyncio.run(
            no_web_url.create_subscription_checkout_session(
                object(), organization_id="org_123"
            )
        )

    no_price = BillingService(
        stripe_client=FakeStripeClient(),
        web_app_url="https://app.test",
    )
    with pytest.raises(RuntimeError, match="STRIPE_MONTHLY_SUBSCRIPTION_PRICE_ID"):
        asyncio.run(
            no_price.create_subscription_checkout_session(
                object(), organization_id="org_123"
            )
        )


def test_billing_amount_and_metadata_helpers() -> None:
    assert normalize_credit_purchase_amount(Decimal("5.00")) == Decimal("5.00")
    assert normalize_credit_purchase_amount(Decimal("500.00")) == Decimal("500.00")
    assert normalize_subscription_credit_amount(Decimal("20.00")) == Decimal("20.00")

    with pytest.raises(ValueError, match="at least"):
        normalize_credit_purchase_amount(Decimal("4.99"))
    with pytest.raises(ValueError, match="at most"):
        normalize_credit_purchase_amount(Decimal("500.01"))
    with pytest.raises(ValueError, match="two decimals"):
        normalize_credit_purchase_amount(Decimal("5.001"))
    with pytest.raises(ValueError, match="positive"):
        normalize_subscription_credit_amount(Decimal("0.00"))

    invoice = {
        "subscription_details": {"subscription": "sub_direct"},
        "parent": {"subscription_details": {"subscription": "sub_parent"}},
        "lines": {
            "data": [
                {"metadata": {"billing_kind": "other"}},
                {
                    "metadata": {
                        "billing_kind": "monthly_subscription",
                        "organization_id": "org_123",
                    }
                },
            ]
        },
    }
    assert _subscription_invoice_subscription_id(invoice) == "sub_direct"
    assert (
        _subscription_invoice_subscription_id(
            {"parent": {"subscription_details": {"subscription": "sub_parent"}}}
        )
        == "sub_parent"
    )
    assert _subscription_invoice_subscription_id([]) is None
    assert _subscription_invoice_metadata(invoice)["organization_id"] == "org_123"
    assert _subscription_invoice_metadata([]) is None
    assert _nested_dict({"a": {"b": 1}}, "a", "b") == 1
    assert _nested_dict({"a": "not-dict"}, "a", "b") is None
    assert _stripe_value({"id": "dict_id"}, "id") == "dict_id"
    assert _stripe_value(type("Obj", (), {"id": "attr_id"})(), "id") == "attr_id"
    assert datetime_from_unix("not-a-timestamp") is None
    with pytest.raises(RuntimeError, match="missing id"):
        _decode_stripe_subscription({"status": "active"})

    duplicate = IntegrityError(
        statement="",
        params={},
        orig=Exception("source_type source_id unique"),
    )
    other = IntegrityError(statement="", params={}, orig=Exception("other"))
    assert _is_duplicate_credit_source_error(duplicate) is True
    assert _is_duplicate_credit_source_error(other) is False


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
    fake.active_subscription = None  # a fresh org: nothing on Stripe either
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
    assert fake.created[1]["organization_id"] == organization_id
    assert fake.created[1]["price_id"] == "price_test_monthly"
    assert fake.created[1]["amount_usd"] == Decimal("20.00")
    assert (
        fake.created[1]["success_url"]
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


def test_subscription_changed_webhook_updates_subscription_state() -> None:
    fake = FakeStripeClient()
    with build_test_client(web_app_url="https://app.dari.test") as client:
        client.app.state.billing_service = _billing(fake)
        token = install_test_supabase_user(
            client.app,
            token="header.billing.subscription_updated",
            subject="sup_billing_subscription_updated",
            email="billing-subscription-updated@example.test",
        )
        bootstrap = client.post(
            "/v1/me/bootstrap",
            headers={"Authorization": f"Bearer {token}"},
        )
        organization_id = bootstrap.json()["organizations"][0]["id"]
        payload = {
            "type": "customer.subscription.updated",
            "data": {
                "object": {
                    "id": "sub_updated_123",
                    "status": "past_due",
                    "cancel_at_period_end": True,
                    "current_period_end": 1_800_000_000,
                    "metadata": {
                        "billing_kind": "monthly_subscription",
                        "organization_id": organization_id,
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
    assert subscriptions[0].provider_subscription_id == "sub_updated_123"
    assert subscriptions[0].status == "past_due"
    assert subscriptions[0].cancel_at_period_end is True
    assert subscriptions[0].current_period_end == datetime.fromtimestamp(
        1_800_000_000, tz=UTC
    ).replace(tzinfo=None)


def test_subscription_deleted_webhook_marks_subscription_deleted() -> None:
    fake = FakeStripeClient()
    with build_test_client(web_app_url="https://app.dari.test") as client:
        client.app.state.billing_service = _billing(fake)
        token = install_test_supabase_user(
            client.app,
            token="header.billing.subscription_deleted",
            subject="sup_billing_subscription_deleted",
            email="billing-subscription-deleted@example.test",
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
                subscription_id="sub_deleted_123",
                status="active",
                cancel_at_period_end=False,
            )
        )
        payload = {
            "type": "customer.subscription.deleted",
            "data": {
                "object": {
                    "id": "sub_deleted_123",
                    "status": "canceled",
                    "metadata": {
                        "billing_kind": "monthly_subscription",
                        "organization_id": organization_id,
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
    assert subscriptions[0].status == "canceled"
    assert subscriptions[0].deleted_at is not None


def test_subscription_changed_webhook_ignores_invalid_or_unknown_events() -> None:
    fake = FakeStripeClient()
    with build_test_client(web_app_url="https://app.dari.test") as client:
        client.app.state.billing_service = _billing(fake)

        ignored = client.post(
            "/v1/billing/stripe/webhook",
            headers={"Stripe-Signature": "test_signature"},
            content=json.dumps({"type": "some.future.event"}).encode("utf-8"),
        )
        invalid_object = client.post(
            "/v1/billing/stripe/webhook",
            headers={"Stripe-Signature": "test_signature"},
            content=json.dumps(
                {
                    "type": "customer.subscription.updated",
                    "data": {"object": "not-an-object"},
                }
            ).encode("utf-8"),
        )
        unknown_org = client.post(
            "/v1/billing/stripe/webhook",
            headers={"Stripe-Signature": "test_signature"},
            content=json.dumps(
                {
                    "type": "customer.subscription.updated",
                    "data": {
                        "object": {
                            "id": "sub_unknown",
                            "status": "active",
                            "metadata": {
                                "billing_kind": "monthly_subscription",
                                "organization_id": "org_missing",
                            },
                        }
                    },
                }
            ).encode("utf-8"),
        )

    assert ignored.status_code == 200
    assert ignored.json() == {"received": True, "credited": False}
    assert invalid_object.status_code == 200
    assert invalid_object.json() == {"received": True, "credited": False}
    assert unknown_org.status_code == 200
    assert unknown_org.json() == {"received": True, "credited": False}


def test_credit_purchase_webhook_ignores_unknown_organization() -> None:
    fake = FakeStripeClient()
    with build_test_client(web_app_url="https://app.dari.test") as client:
        client.app.state.billing_service = _billing(fake)
        response = client.post(
            "/v1/billing/stripe/webhook",
            headers={"Stripe-Signature": "test_signature"},
            content=json.dumps(
                {
                    "type": "checkout.session.completed",
                    "data": {
                        "object": {
                            "id": "cs_unknown",
                            "payment_status": "paid",
                            "metadata": {
                                "billing_kind": "credit_purchase",
                                "organization_id": "org_missing",
                                "credit_amount_usd": "25.00",
                            },
                        }
                    },
                }
            ).encode("utf-8"),
        )

    assert response.status_code == 200
    assert response.json() == {"received": True, "credited": False}


def test_subscription_checkout_webhook_handles_missing_subscription_or_invoice() -> (
    None
):
    fake = FakeStripeClient()
    with build_test_client(web_app_url="https://app.dari.test") as client:
        client.app.state.billing_service = _billing(fake)
        token = install_test_supabase_user(
            client.app,
            token="header.billing.missing_invoice",
            subject="sup_billing_missing_invoice",
            email="billing-missing-invoice@example.test",
            display_name="Billing Missing Invoice",
        )
        organization_id = client.post(
            "/v1/me/bootstrap",
            headers=_auth_headers(token),
        ).json()["organizations"][0]["id"]

        missing_invoice = client.post(
            "/v1/billing/stripe/webhook",
            headers={"Stripe-Signature": "test_signature"},
            content=json.dumps(
                {
                    "type": "checkout.session.completed",
                    "data": {
                        "object": {
                            "id": "cs_missing_invoice",
                            "payment_status": "paid",
                            "metadata": {
                                "billing_kind": "monthly_subscription",
                                "organization_id": organization_id,
                                "credit_amount_usd": "200.00",
                            },
                        }
                    },
                }
            ).encode("utf-8"),
        )
        unknown_kind = client.post(
            "/v1/billing/stripe/webhook",
            headers={"Stripe-Signature": "test_signature"},
            content=json.dumps(
                {
                    "type": "checkout.session.completed",
                    "data": {
                        "object": {
                            "id": "cs_unknown_kind",
                            "payment_status": "paid",
                            "metadata": {
                                "billing_kind": "other",
                                "organization_id": organization_id,
                                "credit_amount_usd": "200.00",
                            },
                        }
                    },
                }
            ).encode("utf-8"),
        )

    assert missing_invoice.status_code == 200
    assert missing_invoice.json() == {"received": True, "credited": False}
    assert unknown_kind.status_code == 200
    assert unknown_kind.json() == {"received": True, "credited": False}


def test_invoice_webhook_ignores_invalid_non_subscription_or_unknown_org_events() -> (
    None
):
    fake = FakeStripeClient()
    with build_test_client(web_app_url="https://app.dari.test") as client:
        client.app.state.billing_service = _billing(fake)
        invalid_shape = client.post(
            "/v1/billing/stripe/webhook",
            headers={"Stripe-Signature": "test_signature"},
            content=json.dumps({"type": "invoice.paid", "data": {"object": {}}}).encode(
                "utf-8"
            ),
        )
        non_subscription = client.post(
            "/v1/billing/stripe/webhook",
            headers={"Stripe-Signature": "test_signature"},
            content=json.dumps(
                {
                    "type": "invoice.paid",
                    "data": {
                        "object": {
                            "id": "in_other",
                            "metadata": {"billing_kind": "credit_purchase"},
                        }
                    },
                }
            ).encode("utf-8"),
        )
        invalid_metadata = client.post(
            "/v1/billing/stripe/webhook",
            headers={"Stripe-Signature": "test_signature"},
            content=json.dumps(
                {
                    "type": "invoice.paid",
                    "data": {
                        "object": {
                            "id": "in_invalid",
                            "metadata": {"billing_kind": "monthly_subscription"},
                        }
                    },
                }
            ).encode("utf-8"),
        )
        unknown_org = client.post(
            "/v1/billing/stripe/webhook",
            headers={"Stripe-Signature": "test_signature"},
            content=json.dumps(
                {
                    "type": "invoice.paid",
                    "data": {
                        "object": {
                            "id": "in_unknown",
                            "metadata": {
                                "billing_kind": "monthly_subscription",
                                "organization_id": "org_missing",
                                "credit_amount_usd": "200.00",
                            },
                        }
                    },
                }
            ).encode("utf-8"),
        )

    assert invalid_shape.status_code == 200
    assert invalid_shape.json() == {"received": True, "credited": False}
    assert non_subscription.status_code == 200
    assert non_subscription.json() == {"received": True, "credited": False}
    assert invalid_metadata.status_code == 400
    assert unknown_org.status_code == 200
    assert unknown_org.json() == {"received": True, "credited": False}


def test_subscription_changed_webhook_ignores_metadata_and_id_edge_cases() -> None:
    fake = FakeStripeClient()
    with build_test_client(web_app_url="https://app.dari.test") as client:
        client.app.state.billing_service = _billing(fake)

        metadata_not_dict = client.post(
            "/v1/billing/stripe/webhook",
            headers={"Stripe-Signature": "test_signature"},
            content=json.dumps(
                {
                    "type": "customer.subscription.updated",
                    "data": {"object": {"metadata": "not-dict"}},
                }
            ).encode("utf-8"),
        )
        non_subscription = client.post(
            "/v1/billing/stripe/webhook",
            headers={"Stripe-Signature": "test_signature"},
            content=json.dumps(
                {
                    "type": "customer.subscription.updated",
                    "data": {
                        "object": {
                            "id": "sub_other",
                            "metadata": {"billing_kind": "other"},
                        }
                    },
                }
            ).encode("utf-8"),
        )
        missing_ids = client.post(
            "/v1/billing/stripe/webhook",
            headers={"Stripe-Signature": "test_signature"},
            content=json.dumps(
                {
                    "type": "customer.subscription.updated",
                    "data": {
                        "object": {
                            "metadata": {
                                "billing_kind": "monthly_subscription",
                                "organization_id": "org_123",
                            }
                        }
                    },
                }
            ).encode("utf-8"),
        )

    assert metadata_not_dict.status_code == 200
    assert metadata_not_dict.json() == {"received": True, "credited": False}
    assert non_subscription.status_code == 200
    assert non_subscription.json() == {"received": True, "credited": False}
    assert missing_ids.status_code == 200
    assert missing_ids.json() == {"received": True, "credited": False}


def test_subscription_service_uses_stripe_fallbacks_for_cancel_and_resume() -> None:
    class CancelFallbackStripeClient(FakeStripeClient):
        def find_active_subscription_for_organization(self, **kwargs):  # noqa: ANN003, ANN201
            self.created.append(kwargs)
            return StripeSubscription(
                id="sub_cancel_fallback",
                status="active",
                cancel_at_period_end=False,
                current_period_end=datetime(2026, 6, 1, tzinfo=UTC),
            )

    class ResumeFallbackStripeClient(FakeStripeClient):
        def find_active_subscription_for_organization(self, **kwargs):  # noqa: ANN003, ANN201
            self.created.append(kwargs)
            return StripeSubscription(
                id="sub_resume_fallback",
                status="active",
                cancel_at_period_end=True,
                current_period_end=datetime(2026, 6, 1, tzinfo=UTC),
            )

    cancel_fake = CancelFallbackStripeClient()
    with build_test_client(web_app_url="https://app.dari.test") as client:
        client.app.state.billing_service = _billing(cancel_fake)
        token = install_test_supabase_user(
            client.app,
            token="header.billing.cancel_fallback",
            subject="sup_billing_cancel_fallback",
            email="billing-cancel-fallback@example.test",
            display_name="Billing Cancel Fallback",
        )
        organization_id = client.post(
            "/v1/me/bootstrap",
            headers=_auth_headers(token),
        ).json()["organizations"][0]["id"]
        cancel_response = client.post(
            f"/v1/billing/organizations/{organization_id}/subscription/cancel",
            headers=_auth_headers(token),
        )

    resume_fake = ResumeFallbackStripeClient()
    with build_test_client(web_app_url="https://app.dari.test") as client:
        client.app.state.billing_service = _billing(resume_fake)
        token = install_test_supabase_user(
            client.app,
            token="header.billing.resume_fallback",
            subject="sup_billing_resume_fallback",
            email="billing-resume-fallback@example.test",
            display_name="Billing Resume Fallback",
        )
        organization_id = client.post(
            "/v1/me/bootstrap",
            headers=_auth_headers(token),
        ).json()["organizations"][0]["id"]
        resume_response = client.post(
            f"/v1/billing/organizations/{organization_id}/subscription/resume",
            headers=_auth_headers(token),
        )

    assert cancel_response.status_code == 200
    assert cancel_response.json()["subscription_id"] == "sub_cancel_fallback"
    assert resume_response.status_code == 200
    assert resume_response.json()["subscription_id"] == "sub_resume_fallback"


def test_billing_private_helpers_cover_deleted_and_integrity_edges() -> None:
    async def run_deleted_subscription_case() -> None:
        with build_test_client(web_app_url="https://app.dari.test") as client:
            token = install_test_supabase_user(
                client.app,
                token="header.billing.deleted_subscription",
                subject="sup_billing_deleted_subscription",
                email="billing-deleted-subscription@example.test",
                display_name="Billing Deleted Subscription",
            )
            organization_id = client.post(
                "/v1/me/bootstrap",
                headers=_auth_headers(token),
            ).json()["organizations"][0]["id"]
            async with client.app.state.db_session_factory() as session:
                deleted_at = datetime(2026, 5, 17, tzinfo=UTC)
                session.add(
                    OrganizationBillingSubscription(
                        id="obs_deleted_edge",
                        organization_id=organization_id,
                        provider="stripe",
                        provider_subscription_id="sub_deleted_edge",
                        status="canceled",
                        cancel_at_period_end=False,
                        deleted_at=deleted_at,
                    )
                )
                await session.commit()
                await _upsert_billing_subscription(
                    session,
                    organization_id=organization_id,
                    subscription_id="sub_deleted_edge",
                    status="active",
                    cancel_at_period_end=False,
                    current_period_end=None,
                    complimentary=False,
                )
                row = await session.scalar(
                    select(OrganizationBillingSubscription).where(
                        OrganizationBillingSubscription.provider_subscription_id
                        == "sub_deleted_edge"
                    )
                )
                assert row.status == "canceled"
                assert row.deleted_at is not None

    class DuplicateGrantSession:
        def __init__(self) -> None:
            self.rolled_back = False

        async def scalar(self, query):  # noqa: ANN001
            del query
            return None

        def add(self, item: object) -> None:
            del item

        async def commit(self) -> None:
            raise IntegrityError(
                "",
                params={},
                orig=Exception("source_type source_id unique"),
            )

        async def rollback(self) -> None:
            self.rolled_back = True

    class UpsertIntegritySession:
        def __init__(self) -> None:
            self.existing = SimpleNamespace(
                organization_id="org_123",
                status="trialing",
                cancel_at_period_end=False,
                current_period_end=None,
                deleted_at=None,
                updated_at=None,
            )
            self.scalar_calls = 0
            self.commit_calls = 0
            self.rolled_back = False
            self.organization = SimpleNamespace(deleted_at=None)

        async def scalar(self, query):  # noqa: ANN001
            del query
            self.scalar_calls += 1
            return None if self.scalar_calls == 1 else self.existing

        def add(self, item: object) -> None:
            del item

        async def get(self, *args, **kwargs):  # noqa: ANN002, ANN003
            return self.organization

        async def commit(self) -> None:
            self.commit_calls += 1
            if self.commit_calls == 1:
                raise IntegrityError("", params={}, orig=Exception("race"))

        async def rollback(self) -> None:
            self.rolled_back = True

    asyncio.run(run_deleted_subscription_case())

    duplicate = DuplicateGrantSession()
    assert (
        asyncio.run(
            _grant_credit_once(
                duplicate,
                organization_id="org_123",
                amount_usd=Decimal("5.00"),
                grant_kind="purchase",
                source_type="stripe_checkout_session",
                source_id="cs_duplicate",
                note="duplicate",
            )
        )
        is False
    )
    assert duplicate.rolled_back is True

    upsert = UpsertIntegritySession()
    asyncio.run(
        _upsert_billing_subscription(
            upsert,
            organization_id="org_123",
            subscription_id="sub_race",
            status="active",
            cancel_at_period_end=True,
            current_period_end=datetime(2026, 6, 1, tzinfo=UTC),
            complimentary=False,
        )
    )
    assert upsert.rolled_back is True
    assert upsert.commit_calls == 2
    assert upsert.existing.status == "active"


def _billing(
    fake: FakeStripeClient, *, complimentary_coupon_id: str | None = "coupon_test_free"
) -> BillingService:
    return BillingService(
        stripe_client=fake,
        web_app_url="https://app.dari.test",
        monthly_subscription_price_id="price_test_monthly",
        complimentary_coupon_id=complimentary_coupon_id,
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


def _bootstrap_org(client, *, tag: str) -> tuple[str, str]:  # noqa: ANN001
    token = install_test_supabase_user(
        client.app,
        token=f"header.{tag}.payload",
        subject=f"sup_{tag}",
        email=f"{tag}@example.test",
        display_name=tag,
    )
    bootstrap = client.post("/v1/me/bootstrap", headers=_auth_headers(token))
    assert bootstrap.status_code == 200
    return token, bootstrap.json()["organizations"][0]["id"]


def test_grant_complimentary_pro_coupons_an_existing_card_backed_subscription() -> None:
    fake = FakeStripeClient()
    billing = _billing(fake)
    with build_test_client() as client:
        _, organization_id = _bootstrap_org(client, tag="comp_existing")
        asyncio.run(
            _seed_billing_subscription(
                client.app,
                organization_id=organization_id,
                subscription_id="sub_paid_1",
                status="active",
                cancel_at_period_end=False,
            )
        )

        async def grant() -> StripeSubscription:
            async with client.app.state.db_session_factory() as session:
                return await billing.grant_complimentary_pro(
                    session, organization_id=organization_id
                )

        granted = asyncio.run(grant())
        rows = asyncio.run(_load_billing_subscriptions(client.app, organization_id))

    # The card stays attached; only the coupon is applied.
    assert fake.created == [
        {"subscription_id": "sub_paid_1", "coupon_id": "coupon_test_free"}
    ]
    assert granted.complimentary is True
    assert [(row.provider_subscription_id, row.complimentary) for row in rows] == [
        ("sub_paid_1", True)
    ]


def test_grant_and_revoke_complimentary_pro_for_a_cardless_organization() -> None:
    fake = FakeStripeClient()
    fake.active_subscription = None
    billing = _billing(fake)
    with build_test_client() as client:
        _, organization_id = _bootstrap_org(client, tag="comp_cardless")

        async def grant() -> None:
            async with client.app.state.db_session_factory() as session:
                await billing.grant_complimentary_pro(
                    session, organization_id=organization_id
                )

        async def revoke() -> StripeSubscription:
            async with client.app.state.db_session_factory() as session:
                return await billing.revoke_complimentary_pro(
                    session, organization_id=organization_id
                )

        async def checkout_blocked() -> bool:
            async with client.app.state.db_session_factory() as session:
                try:
                    await billing.create_subscription_checkout_session(
                        session, organization_id=organization_id
                    )
                except ValueError as exc:
                    return "already has an active Pro plan" in str(exc)
                return False

        asyncio.run(grant())
        after_grant = asyncio.run(
            _load_billing_subscriptions(client.app, organization_id)
        )
        blocked = asyncio.run(checkout_blocked())
        revoked = asyncio.run(revoke())
        after_revoke = asyncio.run(
            _load_billing_subscriptions(client.app, organization_id)
        )

        async def revoke_again() -> str:
            async with client.app.state.db_session_factory() as session:
                try:
                    await billing.revoke_complimentary_pro(
                        session, organization_id=organization_id
                    )
                except ValueError as exc:
                    return str(exc)
                return ""

        second_revoke = asyncio.run(revoke_again())

    created = fake.created[1]
    assert created["organization_id"] == organization_id
    assert created["price_id"] == "price_test_monthly"
    assert created["coupon_id"] == "coupon_test_free"
    assert created["amount_usd"] == Decimal("20.00")
    assert [
        (row.provider_subscription_id, row.complimentary, row.deleted_at is None)
        for row in after_grant
    ] == [("sub_comp_123", True, True)]
    # No card can be added while comped: subscription checkout is refused.
    assert blocked is True
    assert fake.created[2] == {"subscription_id": "sub_comp_123"}
    assert revoked.status == "canceled"
    # The cancelled row keeps its history; it is deleted, so it grants nothing.
    assert [(row.complimentary, row.deleted_at is None) for row in after_revoke] == [
        (True, False)
    ]
    assert "does not have complimentary Pro" in second_revoke


def test_grant_complimentary_pro_requires_coupon_configuration() -> None:
    fake = FakeStripeClient()
    billing = _billing(fake, complimentary_coupon_id=None)
    with build_test_client() as client:
        _, organization_id = _bootstrap_org(client, tag="comp_unconfigured")

        async def grant() -> None:
            async with client.app.state.db_session_factory() as session:
                await billing.grant_complimentary_pro(
                    session, organization_id=organization_id
                )

        with pytest.raises(RuntimeError, match="STRIPE_COMPLIMENTARY_COUPON_ID"):
            asyncio.run(grant())
    assert fake.created == []


def test_subscription_webhook_tracks_complimentary_metadata() -> None:
    fake = FakeStripeClient()
    with build_test_client() as client:
        _, organization_id = _bootstrap_org(client, tag="comp_webhook")
        client.app.state.billing_service = _billing(fake)

        def send(metadata: dict[str, str]) -> None:
            payload = {
                "type": "customer.subscription.updated",
                "data": {
                    "object": {
                        "id": "sub_comp_webhook",
                        "status": "active",
                        "cancel_at_period_end": False,
                        "current_period_end": 1_800_000_000,
                        "metadata": {
                            "billing_kind": "monthly_subscription",
                            "organization_id": organization_id,
                            **metadata,
                        },
                    }
                },
            }
            response = client.post(
                "/v1/billing/stripe/webhook",
                headers={"Stripe-Signature": "test_signature"},
                content=json.dumps(payload).encode("utf-8"),
            )
            assert response.status_code == 200

        send({"complimentary": "true"})
        comped = asyncio.run(_load_billing_subscriptions(client.app, organization_id))
        send({})
        plain = asyncio.run(_load_billing_subscriptions(client.app, organization_id))

    assert [row.complimentary for row in comped] == [True]
    assert [row.complimentary for row in plain] == [False]


def test_sdk_revoke_is_idempotent_and_writes_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, dict[str, object]]] = []

    def make(name: str, result: dict[str, object]):  # noqa: ANN202
        def call(subscription_id: str, **kwargs: object) -> dict[str, object]:
            calls.append((name, {"subscription_id": subscription_id, **kwargs}))
            return result

        return call

    client = StripeSdkCheckoutClient(secret_key="sk_test_123", webhook_secret="whsec_1")
    comp_created = {
        "id": "sub_c",
        "status": "active",
        "metadata": {"complimentary": "true", "complimentary_created": "true"},
    }
    monkeypatch.setattr("stripe.Subscription.retrieve", make("retrieve", comp_created))
    monkeypatch.setattr(
        "stripe.Subscription.cancel",
        make("cancel", {**comp_created, "status": "canceled"}),
    )
    cleared = {"id": "sub_p", "status": "active", "metadata": {}, "discounts": []}
    monkeypatch.setattr("stripe.Subscription.modify", make("modify", cleared))
    cancelled = client.revoke_complimentary_subscription(subscription_id="sub_c")

    # Already cancelled: nothing to do but report it.
    monkeypatch.setattr(
        "stripe.Subscription.retrieve",
        make("retrieve", {**comp_created, "status": "canceled"}),
    )
    client.revoke_complimentary_subscription(subscription_id="sub_c")

    # Card-backed: the coupon and the marker come off in a single write.
    card_backed = {
        "id": "sub_p",
        "status": "active",
        "metadata": {"complimentary": "true"},
        "discounts": ["di_1"],
    }
    monkeypatch.setattr("stripe.Subscription.retrieve", make("retrieve", card_backed))
    resumed = client.revoke_complimentary_subscription(subscription_id="sub_p")

    # The grant had cleared a scheduled cancellation: revoke puts it back.
    had_cancelled = {
        **card_backed,
        "metadata": {
            "complimentary": "true",
            "complimentary_restore_cancellation": "true",
        },
    }
    monkeypatch.setattr("stripe.Subscription.retrieve", make("retrieve", had_cancelled))
    client.revoke_complimentary_subscription(subscription_id="sub_p")

    # The org cancelled while comped: revoke must keep that, not charge the card.
    cancelled_while_comped = {**card_backed, "cancel_at_period_end": True}
    monkeypatch.setattr(
        "stripe.Subscription.retrieve", make("retrieve", cancelled_while_comped)
    )
    client.revoke_complimentary_subscription(subscription_id="sub_p")

    assert [name for name, _ in calls] == [
        "retrieve",
        "cancel",
        "retrieve",
        "retrieve",
        "modify",
        "retrieve",
        "modify",
        "retrieve",
        "modify",
    ]
    cleared = {"complimentary": "", "complimentary_restore_cancellation": ""}
    assert calls[4][1]["discounts"] == "" and calls[4][1]["metadata"] == cleared
    assert calls[4][1]["cancel_at_period_end"] is False
    assert calls[6][1]["cancel_at_period_end"] is True
    assert calls[8][1]["cancel_at_period_end"] is True
    assert cancelled.status == "canceled" and cancelled.complimentary is True
    assert resumed.status == "active" and resumed.complimentary is False


def test_invoice_webhook_keeps_the_complimentary_marker() -> None:
    """A replayed paid-period invoice must not flip a comped row back to paid."""
    fake = FakeStripeClient()
    with build_test_client() as client:
        _, organization_id = _bootstrap_org(client, tag="comp_replay")
        client.app.state.billing_service = _billing(fake)
        asyncio.run(
            _seed_billing_subscription(
                client.app,
                organization_id=organization_id,
                subscription_id="sub_comp_replay",
                status="active",
                cancel_at_period_end=False,
            )
        )

        async def mark_complimentary() -> None:
            async with client.app.state.db_session_factory() as session:
                row = await session.get(
                    OrganizationBillingSubscription, "obs_sub_comp_replay"
                )
                assert row is not None
                row.complimentary = True
                await session.commit()

        asyncio.run(mark_complimentary())
        payload = {
            "type": "invoice.paid",
            "data": {
                "object": {
                    "id": "in_before_comp",
                    "subscription": "sub_comp_replay",
                    "parent": {
                        "subscription_details": {
                            "metadata": {
                                "billing_kind": "monthly_subscription",
                                "organization_id": organization_id,
                                "credit_amount_usd": "20.00",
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
        rows = asyncio.run(_load_billing_subscriptions(client.app, organization_id))

    assert response.status_code == 200
    assert [(row.provider_subscription_id, row.complimentary) for row in rows] == [
        ("sub_comp_replay", True)
    ]


def test_sdk_search_picks_the_newest_subscription_in_a_pro_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, object] = {}

    def search(**kwargs: object) -> dict[str, object]:
        seen.update(kwargs)
        return {
            "data": [
                {"id": "sub_new_canceled", "status": "canceled", "created": 300},
                {"id": "sub_old_unpaid", "status": "unpaid", "created": 100},
                {"id": "sub_mid_past_due", "status": "past_due", "created": 200},
            ]
        }

    monkeypatch.setattr("stripe.Subscription.search", search)
    client = StripeSdkCheckoutClient(secret_key="sk_test_123", webhook_secret="whsec_1")
    found = client.find_active_subscription_for_organization(organization_id="org_1")

    assert found is not None and found.id == "sub_mid_past_due"
    assert "status" not in str(seen["query"])
    assert "metadata['organization_id']:'org_1'" in str(seen["query"])


def test_sdk_grant_remembers_a_live_cancellation_and_never_erases_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    writes: list[dict[str, object]] = []
    live: dict[str, object] = {
        "id": "sub_p",
        "status": "active",
        "cancel_at_period_end": True,
    }

    monkeypatch.setattr("stripe.Subscription.retrieve", lambda *_a, **_k: live)

    def modify(subscription_id: str, **kwargs: object) -> dict[str, object]:
        writes.append(kwargs)
        return {"id": subscription_id, "status": "active", "metadata": {}}

    monkeypatch.setattr("stripe.Subscription.modify", modify)
    client = StripeSdkCheckoutClient(secret_key="sk_test_123", webhook_secret="whsec_1")
    client.apply_complimentary_coupon(subscription_id="sub_p", coupon_id="c")
    live["cancel_at_period_end"] = False  # a repeat grant after the org resumed
    client.apply_complimentary_coupon(subscription_id="sub_p", coupon_id="c")

    # The decision comes from Stripe, and the second write must not carry
    # the key at all; an empty value would erase what the first remembered.
    assert writes[0]["metadata"] == {
        "complimentary": "true",
        "complimentary_restore_cancellation": "true",
    }
    assert writes[1]["metadata"] == {"complimentary": "true"}
    assert all(w["cancel_at_period_end"] is False for w in writes)


def test_sdk_decodes_the_period_end_from_items_on_newer_api_versions() -> None:
    from agent_host.application.stripe_client import _decode_stripe_subscription

    decoded = _decode_stripe_subscription(
        {
            "id": "sub_i",
            "status": "active",
            "cancel_at_period_end": True,
            "items": {"data": [{"current_period_end": 1_800_000_000}]},
            "metadata": {},
        }
    )
    assert decoded.current_period_end == datetime.fromtimestamp(1_800_000_000, tz=UTC)


def test_subscription_checkout_refused_when_only_stripe_knows_the_subscription() -> (
    None
):
    """The guard falls back to Stripe search, and records what it finds."""
    fake = FakeStripeClient()  # its search returns an active sub_test_123
    with build_test_client(web_app_url="https://app.dari.test") as client:
        client.app.state.billing_service = _billing(fake)
        token = install_test_supabase_user(
            client.app,
            token="header.billing.guard",
            subject="sup_billing_guard",
            email="billing-guard@example.test",
        )
        bootstrap = client.post(
            "/v1/me/bootstrap", headers={"Authorization": f"Bearer {token}"}
        )
        organization_id = bootstrap.json()["organizations"][0]["id"]
        response = client.post(
            f"/v1/billing/organizations/{organization_id}/subscription-checkout-sessions",
            headers={"Authorization": f"Bearer {token}"},
        )
        rows = asyncio.run(_load_billing_subscriptions(client.app, organization_id))

    assert response.status_code == 400
    assert "already has an active Pro plan" in response.json()["detail"]
    assert [row.provider_subscription_id for row in rows] == ["sub_test_123"]
    assert all("price_id" not in call for call in fake.created)


def test_paid_checkout_completing_after_a_comp_ends_the_comped_subscription() -> None:
    fake = FakeStripeClient()
    fake.complimentary_ids = {"sub_comp_free"}
    with build_test_client() as client:
        _, organization_id = _bootstrap_org(client, tag="comp_then_checkout")
        client.app.state.billing_service = _billing(fake)
        asyncio.run(
            _seed_billing_subscription(
                client.app,
                organization_id=organization_id,
                subscription_id="sub_comp_free",
                status="active",
                cancel_at_period_end=False,
            )
        )

        async def mark_complimentary() -> None:
            async with client.app.state.db_session_factory() as session:
                row = await session.get(
                    OrganizationBillingSubscription, "obs_sub_comp_free"
                )
                assert row is not None
                row.complimentary = True
                await session.commit()

        asyncio.run(mark_complimentary())
        payload = {
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "id": "cs_late",
                    "payment_status": "paid",
                    "subscription": "sub_paid_late",
                    "invoice": "in_paid_late",
                    "metadata": {
                        "billing_kind": "monthly_subscription",
                        "organization_id": organization_id,
                        "credit_amount_usd": "20.00",
                    },
                }
            },
        }
        response = client.post(
            "/v1/billing/stripe/webhook",
            headers={"Stripe-Signature": "test_signature"},
            content=json.dumps(payload).encode("utf-8"),
        )
        rows = asyncio.run(_load_billing_subscriptions(client.app, organization_id))

    assert response.status_code == 200
    # Cancelled at period end, not revoked: a card-backed comp keeps its
    # coupon until it ends, so nothing bills twice.
    assert fake.created == [{"subscription_id": "sub_comp_free"}]
    assert sorted(
        (
            row.provider_subscription_id,
            row.complimentary,
            row.cancel_at_period_end,
            row.deleted_at is None,
        )
        for row in rows
    ) == [("sub_comp_free", True, True, True), ("sub_paid_late", False, False, True)]
