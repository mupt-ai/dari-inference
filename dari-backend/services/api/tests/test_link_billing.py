"""Dari Link billing: $0.25 a month per connected user beyond the first 100,
or an organization's own terms, through Stripe."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import stripe

from agent_host.application import BillingService, StripeSdkCheckoutClient
from agent_host.application.stripe_client import (
    CreatedCheckoutSession,
    LinkSubscription,
)
from agent_host.db import LinkApp, LinkGrant
from tests.helpers import build_test_client, install_test_supabase_user

NOW = datetime.now(tz=UTC)
PERIOD_START = NOW - timedelta(days=3)
LINK_METADATA = {"billing_kind": "link_users"}


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class FakeLinkStripe:
    """Records what the Link billing asks Stripe for."""

    def __init__(self) -> None:
        self.checkouts: list[dict] = []
        self.invoiced: list[dict] = []
        self.final_invoices: list[dict] = []
        self.canceled: list[str] = []
        self.cancel_at_period_end = False

    def _subscription(self, subscription_id: str = "sub_link") -> LinkSubscription:
        return LinkSubscription(
            id=subscription_id,
            status="active",
            cancel_at_period_end=self.cancel_at_period_end,
            current_period_start=PERIOD_START,
            current_period_end=PERIOD_START + timedelta(days=30),
        )

    def create_link_checkout_session(self, **kwargs):  # noqa: ANN003, ANN201
        self.checkouts.append(kwargs)
        return CreatedCheckoutSession(id="cs_link", url="https://checkout.test/cs_link")

    def get_link_subscription(self, *, subscription_id: str) -> LinkSubscription:
        return self._subscription(subscription_id)

    def set_link_cancel_at_period_end(self, **kwargs):  # noqa: ANN003, ANN201
        if kwargs["cancel_at_period_end"]:
            self.canceled.append(kwargs["subscription_id"])
        if kwargs["subscription_id"] == "sub_link":
            self.cancel_at_period_end = kwargs["cancel_at_period_end"]
        return self._subscription(kwargs["subscription_id"])

    def add_link_users_to_invoice(self, **kwargs) -> bool:  # noqa: ANN003
        self.invoiced.append(kwargs)
        return True

    def invoice_link_users(self, **kwargs) -> None:  # noqa: ANN003
        self.final_invoices.append(kwargs)

    def parse_webhook_event(self, *, payload: bytes, signature: str) -> dict:
        return json.loads(payload)


def _connect_users(client) -> tuple[str, str]:  # noqa: ANN001
    """An owner whose organization has two apps. Alice connected both, Bob
    connected one and left today, Carol left two months ago; Carol is also
    connected to someone else's app. The owner's token and organization."""
    tokens = {
        name: install_test_supabase_user(
            client.app,
            token=f"header.link_billing_{name}.payload",
            subject=f"sup_link_billing_{name}",
            email=f"{name}@example.test",
        )
        for name in ("owner", "alice", "bob", "carol")
    }
    boots = {
        name: client.post("/v1/me/bootstrap", headers=_bearer(token)).json()
        for name, token in tokens.items()
    }
    organization_id = boots["owner"]["organizations"][0]["id"]

    async def seed() -> None:
        async with client.app.state.db_session_factory() as session:
            for app_id, owner in (
                ("lnk_notes", "owner"),
                ("lnk_bench", "owner"),
                ("lnk_other", "bob"),
            ):
                session.add(
                    LinkApp(
                        id=app_id,
                        organization_id=boots[owner]["organizations"][0]["id"],
                        name=app_id,
                        redirect_uris=["https://app.example/callback"],
                    )
                )
            await session.flush()
            for grant_id, app_id, user, created_days_ago, revoked in (
                ("lgr_a1", "lnk_notes", "alice", 40, None),
                ("lgr_a2", "lnk_bench", "alice", 10, None),
                ("lgr_b", "lnk_notes", "bob", 40, NOW),
                ("lgr_c", "lnk_notes", "carol", 90, NOW - timedelta(days=60)),
                ("lgr_c2", "lnk_other", "carol", 5, None),
            ):
                session.add(
                    LinkGrant(
                        id=grant_id,
                        app_id=app_id,
                        user_id=boots[user]["user_id"],
                        organization_id=boots[user]["organizations"][0]["id"],
                        credential_ids=["cred_a", "cred_b"],
                        created_at=NOW - timedelta(days=created_days_ago),
                        revoked_at=revoked,
                    )
                )
            await session.commit()

    asyncio.run(seed())
    return tokens["owner"], organization_id


def _webhook(client, event_type: str, obj: dict) -> dict:  # noqa: ANN001
    response = client.post(
        "/v1/billing/stripe/webhook",
        headers={"Stripe-Signature": "sig"},
        content=json.dumps({"type": event_type, "data": {"object": obj}}),
    )
    assert response.status_code == 200
    return response.json()


def test_link_bills_each_connected_user_beyond_the_free_ones_once_a_period() -> None:
    fake = FakeLinkStripe()
    with build_test_client() as client:
        client.app.state.billing_service = BillingService(
            stripe_client=fake, web_app_url="https://app.dari.test"
        )
        owner, organization_id = _connect_users(client)
        billing = f"/v1/organizations/{organization_id}/link/billing"
        metadata = {**LINK_METADATA, "organization_id": organization_id}

        # Unsubscribed, it shows this month's users: Alice once for her two
        # connections, and Bob, connected until today. Both are free.
        before = client.get(billing, headers=_bearer(owner)).json()
        assert before["subscription"] is None
        assert (before["users"], before["estimated_usd"]) == (2, "0.00")
        assert (before["price_per_user_usd"], before["free_users"]) == ("0.25", 100)
        # Each month counts who was connected then: 75 days ago, only Carol.
        months = {month["month"]: month["users"] for month in before["months"]}
        assert len(months) == 12
        assert months[NOW.replace(day=1).date().isoformat()] == 2
        assert months[(NOW - timedelta(days=75)).replace(day=1).date().isoformat()] == 1

        started = client.post(
            f"{billing}/checkout",
            headers=_bearer(owner),
            json={
                "success_url": "https://console.dari.test/billing?checkout=done",
                "cancel_url": "https://console.dari.test/billing",
            },
        )
        assert started.status_code == 201
        assert started.json() == {"checkout_url": "https://checkout.test/cs_link"}
        assert fake.checkouts[0]["organization_id"] == organization_id

        _webhook(
            client,
            "checkout.session.completed",
            {
                "id": "cs_link",
                "status": "complete",
                "payment_status": "no_payment_required",
                "subscription": "sub_link",
                "metadata": metadata,
            },
        )
        subscribed = client.get(billing, headers=_bearer(owner)).json()
        assert subscribed["subscription"]["status"] == "active"
        assert subscribed["users"] == 2
        assert (
            client.post(
                f"{billing}/checkout",
                headers=_bearer(owner),
                json={
                    "success_url": "https://console.dari.test/billing",
                    "cancel_url": "https://console.dari.test/billing",
                },
            ).status_code
            == 409
        )
        # A second Checkout that finishes anyway is ended, not billed too.
        _webhook(
            client,
            "checkout.session.completed",
            {
                "id": "cs_link_2",
                "status": "complete",
                "subscription": "sub_link_2",
                "metadata": metadata,
            },
        )
        assert fake.canceled == ["sub_link_2"]
        assert (
            client.get(billing, headers=_bearer(owner)).json()["subscription"][
                "cancel_at_period_end"
            ]
            is False
        )

        # Each renewal invoice gets the users of the period that just ended;
        # the first, $0 invoice gets none.
        invoice = {
            "id": "in_renewal",
            "customer": "cus_link",
            "status": "draft",
            "period_start": int((NOW - timedelta(days=30)).timestamp()),
            "period_end": int(NOW.timestamp()),
            "parent": {"subscription_details": {"metadata": metadata}},
        }
        _webhook(
            client,
            "invoice.created",
            {**invoice, "billing_reason": "subscription_create"},
        )
        renewal = {**invoice, "billing_reason": "subscription_cycle"}
        _webhook(client, "invoice.created", renewal)
        assert fake.invoiced == []

        # A platform admin can give the organization its own terms; only an
        # admin. With one free user at 10 cents, the other costs 10 cents.
        admin = install_test_supabase_user(
            client.app,
            token="header.link_billing_admin.payload",
            subject="sup_link_billing_admin",
            email="ben@mupt.ai",
        )
        client.post("/v1/me/bootstrap", headers=_bearer(admin))
        terms_url = f"/v1/admin/organizations/{organization_id}/link-terms"
        terms = {"free_users_per_month": 1, "price_per_user_usd": "0.10"}
        assert client.put(
            terms_url, headers=_bearer(owner), json=terms
        ).status_code == (403)
        assert client.put(
            terms_url, headers=_bearer(admin), json=terms
        ).status_code == (200)
        custom = client.get(billing, headers=_bearer(owner)).json()
        assert custom["free_users"] == 1
        assert Decimal(custom["price_per_user_usd"]) == Decimal("0.10")
        assert Decimal(custom["estimated_usd"]) == Decimal("0.10")
        detail = client.get(
            f"/v1/admin/organizations/{organization_id}", headers=_bearer(admin)
        ).json()
        assert detail["link_terms"]["free_users_per_month"] == 1
        assert detail["link_terms"]["standard_free_users_per_month"] == 100
        _webhook(client, "invoice.created", renewal)
        # Before Stripe API 2025-03-31, the metadata is not under ``parent``.
        _webhook(
            client,
            "invoice.created",
            {
                **{key: value for key, value in renewal.items() if key != "parent"},
                "id": "in_renewal_old_api",
                "subscription_details": {"metadata": metadata},
            },
        )
        assert [
            (item["invoice_id"], item["users"], item["price_per_user_usd"])
            for item in fake.invoiced
        ] == [
            ("in_renewal", 1, Decimal("0.10")),
            ("in_renewal_old_api", 1, Decimal("0.10")),
        ]

        canceled = client.post(f"{billing}/cancel", headers=_bearer(owner)).json()
        assert fake.canceled == ["sub_link_2", "sub_link"]
        assert canceled["subscription"]["cancel_at_period_end"] is True

        # The final, partial period is invoiced once, however often Stripe
        # retries the event.
        ended = {
            "id": "sub_link",
            "status": "canceled",
            "customer": "cus_link",
            "default_payment_method": "pm_link",
            "ended_at": int(NOW.timestamp()),
            "metadata": metadata,
        }
        _webhook(client, "customer.subscription.deleted", ended)
        _webhook(client, "customer.subscription.deleted", ended)
        assert [
            (item["users"], item["payment_method_id"], item["period_start"])
            for item in fake.final_invoices
        ] == [(1, "pm_link", PERIOD_START)]
        assert (
            client.get(billing, headers=_bearer(owner)).json()["subscription"] is None
        )


def test_sdk_adds_users_to_a_renewal_invoice_once(monkeypatch) -> None:  # noqa: ANN001
    created: list[dict] = []
    existing: list[dict] = []

    def list_items(**kwargs):  # noqa: ANN003, ANN202
        assert kwargs["invoice"] == "in_renewal"
        return SimpleNamespace(data=list(existing))

    def create_item(**kwargs):  # noqa: ANN003, ANN202
        created.append(kwargs)
        existing.append({"metadata": kwargs["metadata"]})
        return {"id": "ii_link"}

    monkeypatch.setattr(stripe.InvoiceItem, "list", list_items)
    monkeypatch.setattr(stripe.InvoiceItem, "create", create_item)
    client = StripeSdkCheckoutClient(secret_key="sk_test", webhook_secret="whsec")
    add = {
        "invoice_id": "in_renewal",
        "customer_id": "cus_link",
        "users": 3,
        "free_users": 100,
        "price_per_user_usd": Decimal("0.25"),
        "period_start": NOW - timedelta(days=30),
        "period_end": NOW,
    }

    assert client.add_link_users_to_invoice(**add) is True
    assert client.add_link_users_to_invoice(**add) is False
    [item] = created
    # 3 users at 25 cents each.
    assert (item["quantity"], item["unit_amount_decimal"], item["currency"]) == (
        3,
        "25",
        "usd",
    )
    assert item["invoice"] == "in_renewal"
    assert item["description"] == (
        "Dari Link users beyond the first 100 ($0.25 per user per month)"
    )
