"""Stripe SDK boundary for billing: Checkout, subscriptions, webhooks."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Protocol

import stripe

from .constants import PRO_BILLING_SUBSCRIPTION_STATUSES


BILLING_KIND_CREDIT_PURCHASE = "credit_purchase"
BILLING_KIND_MONTHLY_SUBSCRIPTION = "monthly_subscription"
BILLING_KIND_LINK_USERS = "link_users"


@dataclass(frozen=True, slots=True)
class CreatedCheckoutSession:
    """A Stripe Checkout session created for one purchase amount."""

    id: str
    url: str


@dataclass(frozen=True, slots=True)
class StripeSubscription:
    """A Stripe subscription after cancellation state is changed."""

    id: str
    status: str
    cancel_at_period_end: bool
    current_period_end: datetime | None
    complimentary: bool = False


@dataclass(frozen=True, slots=True)
class LinkSubscription:
    """An organization's Dari Link subscription as Stripe reports it."""

    id: str
    status: str
    cancel_at_period_end: bool
    current_period_start: datetime | None
    current_period_end: datetime | None


class StripeCheckoutClient(Protocol):
    """Small Stripe boundary used by the billing service."""

    def create_checkout_session(
        self,
        *,
        organization_id: str,
        amount_usd: Decimal,
        success_url: str,
        cancel_url: str,
    ) -> CreatedCheckoutSession: ...

    def create_subscription_checkout_session(
        self,
        *,
        organization_id: str,
        price_id: str,
        amount_usd: Decimal,
        success_url: str,
        cancel_url: str,
    ) -> CreatedCheckoutSession: ...

    def cancel_subscription(
        self,
        *,
        subscription_id: str,
    ) -> StripeSubscription: ...

    def resume_subscription(
        self,
        *,
        subscription_id: str,
    ) -> StripeSubscription: ...

    def find_active_subscription_for_organization(
        self,
        *,
        organization_id: str,
    ) -> StripeSubscription | None: ...

    def apply_complimentary_coupon(
        self,
        *,
        subscription_id: str,
        coupon_id: str,
    ) -> StripeSubscription: ...

    def create_complimentary_subscription(
        self,
        *,
        organization_id: str,
        price_id: str,
        coupon_id: str,
        amount_usd: Decimal,
    ) -> StripeSubscription: ...

    def revoke_complimentary_subscription(
        self,
        *,
        subscription_id: str,
    ) -> StripeSubscription: ...

    def create_link_checkout_session(
        self,
        *,
        organization_id: str,
        free_users: int,
        price_per_user_usd: Decimal,
        success_url: str,
        cancel_url: str,
    ) -> CreatedCheckoutSession: ...

    def get_link_subscription(self, *, subscription_id: str) -> LinkSubscription: ...

    def set_link_cancel_at_period_end(
        self,
        *,
        subscription_id: str,
        cancel_at_period_end: bool,
    ) -> LinkSubscription: ...

    def add_link_users_to_invoice(
        self,
        *,
        invoice_id: str,
        customer_id: str,
        users: int,
        free_users: int,
        price_per_user_usd: Decimal,
        period_start: datetime,
        period_end: datetime,
    ) -> bool: ...

    def invoice_link_users(
        self,
        *,
        subscription_id: str,
        customer_id: str,
        payment_method_id: str | None,
        users: int,
        free_users: int,
        price_per_user_usd: Decimal,
        period_start: datetime,
        period_end: datetime,
    ) -> None: ...

    def parse_webhook_event(self, *, payload: bytes, signature: str) -> dict: ...


class StripeSdkCheckoutClient:
    """Stripe SDK client for Checkout sessions and webhook signatures."""

    def __init__(self, *, secret_key: str, webhook_secret: str) -> None:
        if not webhook_secret:
            raise ValueError("STRIPE_WEBHOOK_SECRET is required for Stripe billing.")
        self._secret_key = secret_key
        self._webhook_secret = webhook_secret

    def create_checkout_session(
        self,
        *,
        organization_id: str,
        amount_usd: Decimal,
        success_url: str,
        cancel_url: str,
    ) -> CreatedCheckoutSession:
        amount_cents = int((amount_usd * 100).to_integral_exact())
        try:
            session = stripe.checkout.Session.create(
                api_key=self._secret_key,
                mode="payment",
                line_items=[
                    {
                        "price_data": {
                            "currency": "usd",
                            "unit_amount": amount_cents,
                            "product_data": {"name": "Dari credits"},
                        },
                        "quantity": 1,
                    }
                ],
                success_url=success_url,
                cancel_url=cancel_url,
                metadata={
                    "billing_kind": BILLING_KIND_CREDIT_PURCHASE,
                    "organization_id": organization_id,
                    "credit_amount_usd": str(amount_usd),
                },
            )
        except stripe.StripeError as exc:
            raise RuntimeError("Stripe Checkout session creation failed.") from exc

        checkout_session_id = _stripe_value(session, "id")
        checkout_session_url = _stripe_value(session, "url")
        if not isinstance(checkout_session_id, str) or not isinstance(
            checkout_session_url, str
        ):
            raise RuntimeError("Stripe Checkout session response is missing id or url.")
        return CreatedCheckoutSession(id=checkout_session_id, url=checkout_session_url)

    def create_subscription_checkout_session(
        self,
        *,
        organization_id: str,
        price_id: str,
        amount_usd: Decimal,
        success_url: str,
        cancel_url: str,
    ) -> CreatedCheckoutSession:
        metadata = {
            "billing_kind": BILLING_KIND_MONTHLY_SUBSCRIPTION,
            "organization_id": organization_id,
            "credit_amount_usd": str(amount_usd),
        }
        try:
            session = stripe.checkout.Session.create(
                api_key=self._secret_key,
                mode="subscription",
                line_items=[{"price": price_id, "quantity": 1}],
                success_url=success_url,
                cancel_url=cancel_url,
                metadata=metadata,
                subscription_data={"metadata": metadata},
            )
        except stripe.StripeError as exc:
            raise RuntimeError(
                "Stripe subscription Checkout session creation failed."
            ) from exc

        checkout_session_id = _stripe_value(session, "id")
        checkout_session_url = _stripe_value(session, "url")
        if not isinstance(checkout_session_id, str) or not isinstance(
            checkout_session_url, str
        ):
            raise RuntimeError("Stripe Checkout session response is missing id or url.")
        return CreatedCheckoutSession(id=checkout_session_id, url=checkout_session_url)

    def cancel_subscription(
        self,
        *,
        subscription_id: str,
    ) -> StripeSubscription:
        try:
            subscription = stripe.Subscription.modify(
                subscription_id,
                api_key=self._secret_key,
                cancel_at_period_end=True,
            )
        except stripe.StripeError as exc:
            raise RuntimeError("Stripe subscription cancellation failed.") from exc
        return _decode_stripe_subscription(subscription)

    def resume_subscription(
        self,
        *,
        subscription_id: str,
    ) -> StripeSubscription:
        try:
            subscription = stripe.Subscription.modify(
                subscription_id,
                api_key=self._secret_key,
                cancel_at_period_end=False,
            )
        except stripe.StripeError as exc:
            raise RuntimeError("Stripe subscription resume failed.") from exc
        return _decode_stripe_subscription(subscription)

    def find_active_subscription_for_organization(
        self,
        *,
        organization_id: str,
    ) -> StripeSubscription | None:
        # Stripe search cannot mix AND with OR, so match on metadata and pick
        # the newest subscription in a Pro status here.
        query = (
            "metadata['billing_kind']:'monthly_subscription' "
            f"AND metadata['organization_id']:'{organization_id}'"
        )
        try:
            subscriptions = stripe.Subscription.search(
                api_key=self._secret_key,
                query=query,
                limit=10,
            )
        except stripe.StripeError as exc:
            raise RuntimeError("Stripe subscription lookup failed.") from exc
        data = _stripe_value(subscriptions, "data")
        if not isinstance(data, list):
            return None
        live = [
            subscription
            for subscription in data
            if _stripe_value(subscription, "status")
            in PRO_BILLING_SUBSCRIPTION_STATUSES
        ]
        if not live:
            return None
        newest = max(live, key=lambda item: _stripe_value(item, "created") or 0)
        return _decode_stripe_subscription(newest)

    def apply_complimentary_coupon(
        self,
        *,
        subscription_id: str,
        coupon_id: str,
    ) -> StripeSubscription:
        """Stop charging an existing subscription; the card stays attached.

        A scheduled cancellation is cleared so the comp does not expire with
        the period, and remembered so revoke can put it back. The decision
        reads Stripe, not our row, so a cancellation we have not heard about
        yet is still remembered. Stripe merges metadata, so a repeat grant
        that finds nothing to remember leaves an earlier memory in place.
        """
        metadata = {"complimentary": "true"}
        try:
            live = stripe.Subscription.retrieve(
                subscription_id, api_key=self._secret_key
            )
            if _stripe_value(live, "cancel_at_period_end"):
                metadata["complimentary_restore_cancellation"] = "true"
            subscription = stripe.Subscription.modify(
                subscription_id,
                api_key=self._secret_key,
                discounts=[{"coupon": coupon_id}],
                cancel_at_period_end=False,
                metadata=metadata,
            )
        except stripe.StripeError as exc:
            raise RuntimeError("Stripe complimentary coupon update failed.") from exc
        return _decode_stripe_subscription(subscription)

    def create_complimentary_subscription(
        self,
        *,
        organization_id: str,
        price_id: str,
        coupon_id: str,
        amount_usd: Decimal,
    ) -> StripeSubscription:
        """Start a $0 subscription with no payment method for a card-less org."""
        try:
            customer = stripe.Customer.create(
                api_key=self._secret_key,
                description=f"Dari organization {organization_id}",
                metadata={"organization_id": organization_id},
            )
            subscription = stripe.Subscription.create(
                api_key=self._secret_key,
                customer=_stripe_value(customer, "id"),
                items=[{"price": price_id}],
                discounts=[{"coupon": coupon_id}],
                metadata={
                    "billing_kind": BILLING_KIND_MONTHLY_SUBSCRIPTION,
                    "organization_id": organization_id,
                    "credit_amount_usd": str(amount_usd),
                    "complimentary": "true",
                    # Revoking cancels this subscription instead of charging a
                    # card that was never attached.
                    "complimentary_created": "true",
                },
            )
        except stripe.StripeError as exc:
            raise RuntimeError(
                "Stripe complimentary subscription creation failed."
            ) from exc
        return _decode_stripe_subscription(subscription)

    def revoke_complimentary_subscription(
        self,
        *,
        subscription_id: str,
    ) -> StripeSubscription:
        """Cancel a comp-created subscription, or resume charging a card-backed one.

        Every step is safe to repeat, so a revoke that fails part-way can
        simply be run again.
        """
        try:
            subscription = stripe.Subscription.retrieve(
                subscription_id, api_key=self._secret_key
            )
            if _stripe_metadata(subscription).get("complimentary_created") == "true":
                if _stripe_value(subscription, "status") != "canceled":
                    subscription = stripe.Subscription.cancel(
                        subscription_id, api_key=self._secret_key
                    )
            else:
                # One write, so Stripe emits one event: the coupon, the marker
                # and the cancellation state cannot arrive out of order. Empty
                # values unset the metadata keys.
                metadata = _stripe_metadata(subscription)
                subscription = stripe.Subscription.modify(
                    subscription_id,
                    api_key=self._secret_key,
                    discounts="",
                    # Keep a cancellation the org scheduled while comped, and
                    # restore one the grant cleared. Never charge a card the
                    # org asked us to stop charging.
                    cancel_at_period_end=(
                        bool(_stripe_value(subscription, "cancel_at_period_end"))
                        or metadata.get("complimentary_restore_cancellation") == "true"
                    ),
                    metadata={
                        "complimentary": "",
                        "complimentary_restore_cancellation": "",
                    },
                )
        except stripe.StripeError as exc:
            raise RuntimeError(
                "Stripe complimentary subscription revoke failed."
            ) from exc
        return _decode_stripe_subscription(subscription)

    def create_link_checkout_session(
        self,
        *,
        organization_id: str,
        free_users: int,
        price_per_user_usd: Decimal,
        success_url: str,
        cancel_url: str,
    ) -> CreatedCheckoutSession:
        """A $0 monthly subscription that saves the card; each renewal invoice
        gets its users added by the webhook."""
        metadata = {
            "billing_kind": BILLING_KIND_LINK_USERS,
            "organization_id": organization_id,
        }
        try:
            session = stripe.checkout.Session.create(
                api_key=self._secret_key,
                mode="subscription",
                line_items=[
                    {
                        "price_data": {
                            "currency": "usd",
                            "unit_amount": 0,
                            "recurring": {"interval": "month"},
                            "product_data": {"name": "Dari Link"},
                        },
                        "quantity": 1,
                    }
                ],
                payment_method_collection="always",
                custom_text={
                    "submit": {
                        "message": (
                            f"Billed monthly: ${_usd(price_per_user_usd)} for "
                            "each user connected to your apps that month, after "
                            f"the first {free_users}."
                        )
                    }
                },
                success_url=success_url,
                cancel_url=cancel_url,
                metadata=metadata,
                subscription_data={"metadata": metadata},
            )
        except stripe.StripeError as exc:
            raise RuntimeError("Stripe Link Checkout session creation failed.") from exc
        checkout_session_id = _stripe_value(session, "id")
        checkout_session_url = _stripe_value(session, "url")
        if not isinstance(checkout_session_id, str) or not isinstance(
            checkout_session_url, str
        ):
            raise RuntimeError("Stripe Checkout session response is missing id or url.")
        return CreatedCheckoutSession(id=checkout_session_id, url=checkout_session_url)

    def get_link_subscription(self, *, subscription_id: str) -> LinkSubscription:
        try:
            subscription = stripe.Subscription.retrieve(
                subscription_id, api_key=self._secret_key
            )
        except stripe.StripeError as exc:
            raise RuntimeError("Stripe subscription lookup failed.") from exc
        return decode_link_subscription(subscription)

    def set_link_cancel_at_period_end(
        self,
        *,
        subscription_id: str,
        cancel_at_period_end: bool,
    ) -> LinkSubscription:
        try:
            subscription = stripe.Subscription.modify(
                subscription_id,
                api_key=self._secret_key,
                cancel_at_period_end=cancel_at_period_end,
            )
        except stripe.StripeError as exc:
            raise RuntimeError("Stripe subscription update failed.") from exc
        return decode_link_subscription(subscription)

    def add_link_users_to_invoice(
        self,
        *,
        invoice_id: str,
        customer_id: str,
        users: int,
        free_users: int,
        price_per_user_usd: Decimal,
        period_start: datetime,
        period_end: datetime,
    ) -> bool:
        """Add the period's users to a draft renewal invoice, once."""
        try:
            items = stripe.InvoiceItem.list(
                api_key=self._secret_key, invoice=invoice_id, limit=100
            )
            if any(
                _stripe_metadata(item).get("billing_kind") == BILLING_KIND_LINK_USERS
                for item in _stripe_value(items, "data") or []
            ):
                return False
            stripe.InvoiceItem.create(
                api_key=self._secret_key,
                idempotency_key=f"link-users-{invoice_id}",
                customer=customer_id,
                invoice=invoice_id,
                **_link_users_item(
                    users, free_users, price_per_user_usd, period_start, period_end
                ),
            )
        except stripe.StripeError as exc:
            raise RuntimeError("Stripe Link invoice item creation failed.") from exc
        return True

    def invoice_link_users(
        self,
        *,
        subscription_id: str,
        customer_id: str,
        payment_method_id: str | None,
        users: int,
        free_users: int,
        price_per_user_usd: Decimal,
        period_start: datetime,
        period_end: datetime,
    ) -> None:
        """Invoice an ended subscription's final, partial period, which no
        renewal invoice covers."""
        try:
            stripe.InvoiceItem.create(
                api_key=self._secret_key,
                idempotency_key=f"link-final-item-{subscription_id}",
                customer=customer_id,
                **_link_users_item(
                    users, free_users, price_per_user_usd, period_start, period_end
                ),
            )
            invoice: dict[str, Any] = {
                "customer": customer_id,
                "auto_advance": True,
                "collection_method": "charge_automatically",
                "pending_invoice_items_behavior": "include",
                "metadata": {
                    "billing_kind": BILLING_KIND_LINK_USERS,
                    "subscription": subscription_id,
                },
            }
            # Checkout saves the card on the subscription, not the customer.
            if payment_method_id is not None:
                invoice["default_payment_method"] = payment_method_id
            stripe.Invoice.create(
                api_key=self._secret_key,
                idempotency_key=f"link-final-invoice-{subscription_id}",
                **invoice,
            )
        except stripe.StripeError as exc:
            raise RuntimeError("Stripe Link final invoice creation failed.") from exc

    def parse_webhook_event(self, *, payload: bytes, signature: str) -> dict:
        try:
            event = stripe.Webhook.construct_event(
                payload=payload,
                sig_header=signature,
                secret=self._webhook_secret,
            )
        except (ValueError, stripe.SignatureVerificationError) as exc:
            raise ValueError(str(exc)) from exc
        if hasattr(event, "to_dict_recursive"):
            decoded = event.to_dict_recursive()
        elif isinstance(event, dict):
            decoded = event
        else:
            decoded = dict(event)
        if not isinstance(decoded, dict):
            raise ValueError("Stripe webhook payload must be a JSON object.")
        return decoded


def _decode_stripe_subscription(subscription: Any) -> StripeSubscription:
    subscription_id = _stripe_value(subscription, "id")
    if not isinstance(subscription_id, str):
        raise RuntimeError("Stripe subscription response is missing id.")
    status = _stripe_value(subscription, "status")
    return StripeSubscription(
        id=subscription_id,
        status=status if isinstance(status, str) else "unknown",
        cancel_at_period_end=bool(_stripe_value(subscription, "cancel_at_period_end")),
        current_period_end=datetime_from_unix(
            _period_value(subscription, "current_period_end")
        ),
        complimentary=_stripe_metadata(subscription).get("complimentary") == "true",
    )


def decode_link_subscription(subscription: Any) -> LinkSubscription:
    """A Link subscription from an SDK response or a webhook event's object."""
    subscription_id = _stripe_value(subscription, "id")
    if not isinstance(subscription_id, str):
        raise RuntimeError("Stripe subscription response is missing id.")
    status = _stripe_value(subscription, "status")
    return LinkSubscription(
        id=subscription_id,
        status=status if isinstance(status, str) else "unknown",
        cancel_at_period_end=bool(_stripe_value(subscription, "cancel_at_period_end")),
        current_period_start=datetime_from_unix(
            _period_value(subscription, "current_period_start")
        ),
        current_period_end=datetime_from_unix(
            _period_value(subscription, "current_period_end")
        ),
    )


def _usd(amount: Decimal) -> str:
    """A price as written: $0.25, $1, $0.125."""
    text = format(amount.normalize(), "f")
    return text if "." not in text or len(text.split(".")[1]) > 1 else f"{text}0"


def _link_users_item(
    users: int,
    free_users: int,
    price_per_user_usd: Decimal,
    period_start: datetime,
    period_end: datetime,
) -> dict[str, Any]:
    cents = price_per_user_usd * 100
    return {
        "currency": "usd",
        "quantity": users,
        "unit_amount_decimal": format(cents.normalize(), "f"),
        "description": (
            f"Dari Link users beyond the first {free_users} "
            f"(${_usd(price_per_user_usd)} per user per month)"
        ),
        "period": {
            "start": int(period_start.timestamp()),
            "end": int(period_end.timestamp()),
        },
        "metadata": {"billing_kind": BILLING_KIND_LINK_USERS},
    }


def _period_value(subscription: Any, key: str) -> Any:
    """Newer Stripe API versions carry the period on the items instead."""
    value = _stripe_value(subscription, key)
    if value is not None:
        return value
    items = _stripe_value(_stripe_value(subscription, "items") or {}, "data") or []
    return _stripe_value(items[0], key) if items else None


def datetime_from_unix(value: Any) -> datetime | None:
    if isinstance(value, int | float):
        return datetime.fromtimestamp(value, tz=UTC)
    return None


def _stripe_value(obj: Any, key: str) -> Any:
    if isinstance(obj, dict):
        return obj.get(key)
    return getattr(obj, key, None)


def _stripe_metadata(obj: Any) -> dict[str, Any]:
    metadata = _stripe_value(obj, "metadata")
    return metadata if isinstance(metadata, dict) else {}
