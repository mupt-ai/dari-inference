"""Credit purchase billing use cases."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
import hmac
import hashlib
import json
import time
from typing import Protocol
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.db import OrganizationCreditGrant
from agent_host.domain import generate_prefixed_id

MINIMUM_CREDIT_PURCHASE_USD = Decimal("5.00")
MAXIMUM_CREDIT_PURCHASE_USD = Decimal("500.00")
_CENTS = Decimal("0.01")
_CREDIT_SCALE = Decimal("0.0000000001")


@dataclass(frozen=True, slots=True)
class CreatedCheckoutSession:
    """A Stripe Checkout session created for one purchase amount."""

    id: str
    url: str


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

    def parse_webhook_event(self, *, payload: bytes, signature: str) -> dict: ...


class UrlLibStripeCheckoutClient:
    """Minimal Stripe API client for Checkout sessions and webhook signatures."""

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
        amount_cents = _amount_to_cents(amount_usd)
        form = urlencode(
            {
                "mode": "payment",
                "line_items[0][price_data][currency]": "usd",
                "line_items[0][price_data][unit_amount]": str(amount_cents),
                "line_items[0][price_data][product_data][name]": "Dari credits",
                "line_items[0][quantity]": "1",
                "success_url": success_url,
                "cancel_url": cancel_url,
                "metadata[organization_id]": organization_id,
                "metadata[credit_amount_usd]": str(amount_usd),
            }
        ).encode("utf-8")
        request = Request(
            "https://api.stripe.com/v1/checkout/sessions",
            data=form,
            headers={
                "Authorization": f"Bearer {self._secret_key}",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            method="POST",
        )
        with urlopen(request, timeout=15) as response:  # noqa: S310 - Stripe HTTPS API
            body = json.loads(response.read().decode("utf-8"))
        return CreatedCheckoutSession(id=body["id"], url=body["url"])

    def parse_webhook_event(self, *, payload: bytes, signature: str) -> dict:
        _verify_stripe_signature(
            payload=payload,
            signature_header=signature,
            webhook_secret=self._webhook_secret,
        )
        decoded = json.loads(payload.decode("utf-8"))
        if not isinstance(decoded, dict):
            raise ValueError("Stripe webhook payload must be a JSON object.")
        return decoded


class BillingService:
    """Create Stripe Checkout sessions and convert paid sessions into credits."""

    def __init__(
        self,
        *,
        stripe_client: StripeCheckoutClient | None,
        web_app_url: str | None,
    ) -> None:
        self._stripe_client = stripe_client
        self._web_app_url = web_app_url.rstrip("/") if web_app_url else None

    @property
    def minimum_purchase_usd(self) -> Decimal:
        return MINIMUM_CREDIT_PURCHASE_USD

    @property
    def maximum_purchase_usd(self) -> Decimal:
        return MAXIMUM_CREDIT_PURCHASE_USD

    async def create_checkout_session(
        self,
        *,
        organization_id: str,
        amount_usd: Decimal,
    ) -> CreatedCheckoutSession:
        if self._stripe_client is None:
            raise RuntimeError("Stripe billing is not configured.")
        if self._web_app_url is None:
            raise RuntimeError("DARI_WEB_APP_URL is required for Stripe Checkout.")
        normalized_amount = normalize_credit_purchase_amount(amount_usd)
        success_url = f"{self._web_app_url}/usage?checkout=success"
        cancel_url = f"{self._web_app_url}/usage?checkout=cancelled"
        return await asyncio.to_thread(
            self._stripe_client.create_checkout_session,
            organization_id=organization_id,
            amount_usd=normalized_amount,
            success_url=success_url,
            cancel_url=cancel_url,
        )

    async def handle_stripe_webhook(
        self,
        session: AsyncSession,
        *,
        payload: bytes,
        signature: str,
    ) -> bool:
        if self._stripe_client is None:
            raise RuntimeError("Stripe billing is not configured.")
        event = self._stripe_client.parse_webhook_event(
            payload=payload,
            signature=signature,
        )
        if event.get("type") != "checkout.session.completed":
            return False
        obj = event.get("data", {}).get("object", {})
        if obj.get("payment_status") != "paid":
            return False
        checkout_session_id = obj.get("id")
        metadata = obj.get("metadata") or {}
        if not isinstance(checkout_session_id, str) or not isinstance(metadata, dict):
            raise ValueError("Stripe checkout session webhook is missing metadata.")
        organization_id = metadata.get("organization_id")
        amount_raw = metadata.get("credit_amount_usd")
        if not isinstance(organization_id, str) or amount_raw is None:
            raise ValueError("Stripe checkout session webhook has invalid metadata.")
        amount_usd = normalize_credit_purchase_amount(Decimal(str(amount_raw)))

        existing = await session.scalar(
            select(OrganizationCreditGrant.id).where(
                OrganizationCreditGrant.source_type == "stripe_checkout_session",
                OrganizationCreditGrant.source_id == checkout_session_id,
                OrganizationCreditGrant.deleted_at.is_(None),
            )
        )
        if existing is not None:
            return False

        session.add(
            OrganizationCreditGrant(
                id=generate_prefixed_id("ocg"),
                organization_id=organization_id,
                amount_usd=amount_usd.quantize(_CREDIT_SCALE),
                grant_kind="purchase",
                source_type="stripe_checkout_session",
                source_id=checkout_session_id,
                note=f"Stripe credit purchase: ${amount_usd:.2f} credits",
                expires_at=None,
            )
        )
        try:
            await session.commit()
        except IntegrityError as exc:
            if _is_duplicate_credit_source_error(exc):
                await session.rollback()
                return False
            raise
        return True


def normalize_credit_purchase_amount(amount_usd: Decimal) -> Decimal:
    """Validate and normalize a user-selected credit purchase amount."""
    normalized = amount_usd.quantize(_CENTS, rounding=ROUND_HALF_UP)
    if normalized != amount_usd:
        raise ValueError("Credit purchase amount must have at most two decimals.")
    if normalized < MINIMUM_CREDIT_PURCHASE_USD:
        raise ValueError(
            f"Credit purchase amount must be at least ${MINIMUM_CREDIT_PURCHASE_USD}."
        )
    if normalized > MAXIMUM_CREDIT_PURCHASE_USD:
        raise ValueError(
            f"Credit purchase amount must be at most ${MAXIMUM_CREDIT_PURCHASE_USD}."
        )
    return normalized


def _amount_to_cents(amount_usd: Decimal) -> int:
    return int((normalize_credit_purchase_amount(amount_usd) * 100).to_integral_exact())


def _is_duplicate_credit_source_error(exc: IntegrityError) -> bool:
    message = str(exc.orig).lower()
    return "uq_organization_credit_grants_stripe_checkout_session" in message or (
        "source_type" in message and "source_id" in message and "unique" in message
    )


def _verify_stripe_signature(
    *,
    payload: bytes,
    signature_header: str,
    webhook_secret: str,
    tolerance_seconds: int = 300,
) -> None:
    parts = dict(
        part.split("=", 1) for part in signature_header.split(",") if "=" in part
    )
    timestamp = parts.get("t")
    expected = parts.get("v1")
    if timestamp is None or expected is None:
        raise ValueError("Invalid Stripe signature header.")
    if abs(int(time.time()) - int(timestamp)) > tolerance_seconds:
        raise ValueError("Stripe signature timestamp is outside tolerance.")
    signed_payload = f"{timestamp}.".encode("utf-8") + payload
    digest = hmac.new(
        webhook_secret.encode("utf-8"),
        signed_payload,
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(digest, expected):
        raise ValueError("Invalid Stripe signature.")
