"""Billing and credit-purchase API contracts."""

from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel, Field


class CreditPurchaseConfigResponseBody(BaseModel):
    """Credit purchase limits for the dashboard."""

    minimum_amount_usd: Decimal
    maximum_amount_usd: Decimal


class CreateCreditCheckoutSessionPayload(BaseModel):
    """Request to create a Stripe Checkout session for credits."""

    amount_usd: Decimal = Field(gt=0)


class CreateCreditCheckoutSessionResponseBody(BaseModel):
    """Stripe Checkout redirect details."""

    checkout_session_id: str
    checkout_url: str
