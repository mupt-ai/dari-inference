"""Credit purchase billing use cases."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import logging
from datetime import UTC, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Protocol

import stripe
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.db import (
    Organization,
    OrganizationBillingSubscription,
    OrganizationCreditGrant,
)
from agent_host.domain import generate_prefixed_id

from .constants import (
    PRO_BILLING_SUBSCRIPTION_STATUSES,
    PRO_ORGANIZATION_CONCURRENCY_LIMIT,
)

MINIMUM_CREDIT_PURCHASE_USD = Decimal("5.00")
MAXIMUM_CREDIT_PURCHASE_USD = Decimal("500.00")
MONTHLY_SUBSCRIPTION_CREDIT_USD = Decimal("200.00")
_CENTS = Decimal("0.01")
_CREDIT_SCALE = Decimal("0.0000000001")
_BILLING_KIND_CREDIT_PURCHASE = "credit_purchase"
_BILLING_KIND_MONTHLY_SUBSCRIPTION = "monthly_subscription"

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class CreatedCheckoutSession:
    """A Stripe Checkout session created for one purchase amount."""

    id: str
    url: str


@dataclass(frozen=True, slots=True)
class CanceledSubscription:
    """A Stripe subscription after cancellation state is changed."""

    id: str
    status: str
    cancel_at_period_end: bool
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
    ) -> CanceledSubscription: ...

    def resume_subscription(
        self,
        *,
        subscription_id: str,
    ) -> CanceledSubscription: ...

    def find_active_subscription_for_organization(
        self,
        *,
        organization_id: str,
    ) -> CanceledSubscription | None: ...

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
        amount_cents = _amount_to_cents(amount_usd)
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
                    "billing_kind": _BILLING_KIND_CREDIT_PURCHASE,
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
            "billing_kind": _BILLING_KIND_MONTHLY_SUBSCRIPTION,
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
    ) -> CanceledSubscription:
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
    ) -> CanceledSubscription:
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
    ) -> CanceledSubscription | None:
        query = (
            "metadata['billing_kind']:'monthly_subscription' "
            f"AND metadata['organization_id']:'{organization_id}' "
            "AND status:'active'"
        )
        try:
            subscriptions = stripe.Subscription.search(
                api_key=self._secret_key,
                query=query,
                limit=1,
            )
        except stripe.StripeError as exc:
            raise RuntimeError("Stripe subscription lookup failed.") from exc
        data = _stripe_value(subscriptions, "data")
        if not isinstance(data, list) or not data:
            return None
        return _decode_stripe_subscription(data[0])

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


class BillingService:
    """Create Stripe Checkout sessions and convert paid sessions into credits."""

    def __init__(
        self,
        *,
        stripe_client: StripeCheckoutClient | None,
        web_app_url: str | None,
        monthly_subscription_price_id: str | None = None,
    ) -> None:
        self._stripe_client = stripe_client
        self._web_app_url = web_app_url.rstrip("/") if web_app_url else None
        self._monthly_subscription_price_id = monthly_subscription_price_id

    @property
    def minimum_purchase_usd(self) -> Decimal:
        return MINIMUM_CREDIT_PURCHASE_USD

    @property
    def maximum_purchase_usd(self) -> Decimal:
        return MAXIMUM_CREDIT_PURCHASE_USD

    @property
    def monthly_subscription_credit_usd(self) -> Decimal:
        return MONTHLY_SUBSCRIPTION_CREDIT_USD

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

    async def create_subscription_checkout_session(
        self,
        *,
        organization_id: str,
    ) -> CreatedCheckoutSession:
        if self._stripe_client is None:
            raise RuntimeError("Stripe billing is not configured.")
        if self._web_app_url is None:
            raise RuntimeError("DARI_WEB_APP_URL is required for Stripe Checkout.")
        if self._monthly_subscription_price_id is None:
            raise RuntimeError(
                "STRIPE_MONTHLY_SUBSCRIPTION_PRICE_ID is required for subscription Checkout."
            )
        amount_usd = MONTHLY_SUBSCRIPTION_CREDIT_USD
        success_url = f"{self._web_app_url}/usage?checkout=subscription_success"
        cancel_url = f"{self._web_app_url}/usage?checkout=subscription_cancelled"
        return await asyncio.to_thread(
            self._stripe_client.create_subscription_checkout_session,
            organization_id=organization_id,
            price_id=self._monthly_subscription_price_id,
            amount_usd=amount_usd,
            success_url=success_url,
            cancel_url=cancel_url,
        )

    async def cancel_subscription(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
    ) -> CanceledSubscription:
        if self._stripe_client is None:
            raise RuntimeError("Stripe billing is not configured.")
        subscription_id = await _active_subscription_id_for_organization(
            session,
            organization_id=organization_id,
        )
        if subscription_id is None:
            fallback = await asyncio.to_thread(
                self._stripe_client.find_active_subscription_for_organization,
                organization_id=organization_id,
            )
            if fallback is None:
                raise ValueError("This organization does not have an active Pro plan.")
            subscription_id = fallback.id
            await _upsert_billing_subscription(
                session,
                organization_id=organization_id,
                subscription_id=fallback.id,
                status=fallback.status,
                cancel_at_period_end=fallback.cancel_at_period_end,
                current_period_end=fallback.current_period_end,
            )
        canceled = await asyncio.to_thread(
            self._stripe_client.cancel_subscription,
            subscription_id=subscription_id,
        )
        await _upsert_billing_subscription(
            session,
            organization_id=organization_id,
            subscription_id=canceled.id,
            status=canceled.status,
            cancel_at_period_end=canceled.cancel_at_period_end,
            current_period_end=canceled.current_period_end,
        )
        return canceled

    async def resume_subscription(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
    ) -> CanceledSubscription:
        if self._stripe_client is None:
            raise RuntimeError("Stripe billing is not configured.")
        subscription_id = (
            await _scheduled_cancellation_subscription_id_for_organization(
                session,
                organization_id=organization_id,
            )
        )
        if subscription_id is None:
            fallback = await asyncio.to_thread(
                self._stripe_client.find_active_subscription_for_organization,
                organization_id=organization_id,
            )
            if fallback is None or not fallback.cancel_at_period_end:
                raise ValueError(
                    "This organization does not have a scheduled Pro cancellation."
                )
            subscription_id = fallback.id
            await _upsert_billing_subscription(
                session,
                organization_id=organization_id,
                subscription_id=fallback.id,
                status=fallback.status,
                cancel_at_period_end=fallback.cancel_at_period_end,
                current_period_end=fallback.current_period_end,
            )
        resumed = await asyncio.to_thread(
            self._stripe_client.resume_subscription,
            subscription_id=subscription_id,
        )
        await _upsert_billing_subscription(
            session,
            organization_id=organization_id,
            subscription_id=resumed.id,
            status=resumed.status,
            cancel_at_period_end=resumed.cancel_at_period_end,
            current_period_end=resumed.current_period_end,
        )
        return resumed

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
        event_type = event.get("type")
        if event_type == "checkout.session.completed":
            return await self._handle_checkout_session_completed(session, event)
        if event_type == "invoice.paid":
            return await self._handle_invoice_paid(session, event)
        if event_type in {
            "customer.subscription.updated",
            "customer.subscription.deleted",
        }:
            return await self._handle_subscription_changed(session, event)
        return False

    async def _handle_checkout_session_completed(
        self,
        session: AsyncSession,
        event: dict,
    ) -> bool:
        obj = event.get("data", {}).get("object", {})
        if obj.get("payment_status") != "paid":
            return False
        checkout_session_id = obj.get("id")
        metadata = obj.get("metadata") or {}
        if not isinstance(checkout_session_id, str) or not isinstance(metadata, dict):
            raise ValueError("Stripe checkout session webhook is missing metadata.")
        billing_kind = metadata.get("billing_kind") or _BILLING_KIND_CREDIT_PURCHASE
        organization_id = metadata.get("organization_id")
        amount_raw = metadata.get("credit_amount_usd")
        if not isinstance(organization_id, str) or amount_raw is None:
            raise ValueError("Stripe checkout session webhook has invalid metadata.")
        if billing_kind == _BILLING_KIND_CREDIT_PURCHASE:
            if not await _billable_organization_exists(
                session,
                organization_id=organization_id,
            ):
                logger.warning(
                    "Ignoring Stripe billing event for unknown or deleted organization.",
                    extra={
                        "stripe_event_type": "checkout.session.completed",
                        "organization_id": organization_id,
                        "stripe_source_id": checkout_session_id,
                    },
                )
                return False
            amount_usd = normalize_credit_purchase_amount(Decimal(str(amount_raw)))
            return await _grant_credit_once(
                session,
                organization_id=organization_id,
                amount_usd=amount_usd,
                grant_kind="purchase",
                source_type="stripe_checkout_session",
                source_id=checkout_session_id,
                note=f"Stripe credit purchase: ${amount_usd:.2f} credits",
            )
        if billing_kind == _BILLING_KIND_MONTHLY_SUBSCRIPTION:
            if not await _billable_organization_exists(
                session,
                organization_id=organization_id,
            ):
                logger.warning(
                    "Ignoring Stripe billing event for unknown or deleted organization.",
                    extra={
                        "stripe_event_type": "checkout.session.completed",
                        "organization_id": organization_id,
                        "stripe_source_id": checkout_session_id,
                    },
                )
                return False
            amount_usd = normalize_subscription_credit_amount(Decimal(str(amount_raw)))
            subscription_id = obj.get("subscription")
            if isinstance(subscription_id, str):
                await _upsert_billing_subscription(
                    session,
                    organization_id=organization_id,
                    subscription_id=subscription_id,
                    status="active",
                    cancel_at_period_end=False,
                    current_period_end=None,
                    preserve_cancellation_state=True,
                )
            else:
                await _ensure_pro_organization_concurrency_limit(
                    session,
                    organization_id=organization_id,
                    commit=True,
                )
            invoice_id = obj.get("invoice")
            if not isinstance(invoice_id, str):
                return False
            return await _grant_monthly_subscription_credit(
                session,
                organization_id=organization_id,
                amount_usd=amount_usd,
                invoice_id=invoice_id,
            )
        return False

    async def _handle_invoice_paid(
        self,
        session: AsyncSession,
        event: dict,
    ) -> bool:
        obj = event.get("data", {}).get("object", {})
        invoice_id = obj.get("id")
        metadata = _subscription_invoice_metadata(obj)
        if not isinstance(invoice_id, str) or metadata is None:
            return False
        if metadata.get("billing_kind") != _BILLING_KIND_MONTHLY_SUBSCRIPTION:
            return False
        organization_id = metadata.get("organization_id")
        amount_raw = metadata.get("credit_amount_usd")
        if not isinstance(organization_id, str) or amount_raw is None:
            raise ValueError(
                "Stripe invoice webhook has invalid subscription metadata."
            )
        if not await _billable_organization_exists(
            session,
            organization_id=organization_id,
        ):
            logger.warning(
                "Ignoring Stripe billing event for unknown or deleted organization.",
                extra={
                    "stripe_event_type": "invoice.paid",
                    "organization_id": organization_id,
                    "stripe_source_id": invoice_id,
                },
            )
            return False
        amount_usd = normalize_subscription_credit_amount(Decimal(str(amount_raw)))
        subscription_id = _subscription_invoice_subscription_id(obj)
        if isinstance(subscription_id, str):
            await _upsert_billing_subscription(
                session,
                organization_id=organization_id,
                subscription_id=subscription_id,
                status="active",
                cancel_at_period_end=False,
                current_period_end=None,
                preserve_cancellation_state=True,
            )
        else:
            await _ensure_pro_organization_concurrency_limit(
                session,
                organization_id=organization_id,
                commit=True,
            )
        return await _grant_monthly_subscription_credit(
            session,
            organization_id=organization_id,
            amount_usd=amount_usd,
            invoice_id=invoice_id,
        )

    async def _handle_subscription_changed(
        self,
        session: AsyncSession,
        event: dict,
    ) -> bool:
        obj = event.get("data", {}).get("object", {})
        if not isinstance(obj, dict):
            return False
        metadata = obj.get("metadata") or {}
        if not isinstance(metadata, dict):
            return False
        if metadata.get("billing_kind") != _BILLING_KIND_MONTHLY_SUBSCRIPTION:
            return False
        organization_id = metadata.get("organization_id")
        subscription_id = obj.get("id")
        status = obj.get("status")
        if not isinstance(organization_id, str) or not isinstance(subscription_id, str):
            return False
        if not await _billable_organization_exists(
            session,
            organization_id=organization_id,
        ):
            logger.warning(
                "Ignoring Stripe billing event for unknown or deleted organization.",
                extra={
                    "stripe_event_type": str(
                        event.get("type") or "customer.subscription.changed"
                    ),
                    "organization_id": organization_id,
                    "stripe_source_id": subscription_id,
                },
            )
            return False
        await _upsert_billing_subscription(
            session,
            organization_id=organization_id,
            subscription_id=subscription_id,
            status=status if isinstance(status, str) else "unknown",
            cancel_at_period_end=bool(obj.get("cancel_at_period_end")),
            current_period_end=_datetime_from_unix(obj.get("current_period_end")),
            deleted=event.get("type") == "customer.subscription.deleted",
        )
        return True


def normalize_credit_purchase_amount(amount_usd: Decimal) -> Decimal:
    """Validate and normalize a user-selected credit purchase amount."""
    normalized = _normalize_usd_cents(amount_usd, label="Credit purchase amount")
    if normalized < MINIMUM_CREDIT_PURCHASE_USD:
        raise ValueError(
            f"Credit purchase amount must be at least ${MINIMUM_CREDIT_PURCHASE_USD}."
        )
    if normalized > MAXIMUM_CREDIT_PURCHASE_USD:
        raise ValueError(
            f"Credit purchase amount must be at most ${MAXIMUM_CREDIT_PURCHASE_USD}."
        )
    return normalized


def normalize_subscription_credit_amount(amount_usd: Decimal) -> Decimal:
    """Validate and normalize a configured subscription credit amount."""
    return _normalize_usd_cents(amount_usd, label="Subscription credit amount")


def _normalize_usd_cents(amount_usd: Decimal, *, label: str) -> Decimal:
    normalized = amount_usd.quantize(_CENTS, rounding=ROUND_HALF_UP)
    if normalized != amount_usd:
        raise ValueError(f"{label} must have at most two decimals.")
    if normalized <= 0:
        raise ValueError(f"{label} must be positive.")
    return normalized


async def _billable_organization_exists(
    session: AsyncSession,
    *,
    organization_id: str,
) -> bool:
    organization = await session.scalar(
        select(Organization.id).where(
            Organization.id == organization_id,
            Organization.deleted_at.is_(None),
        )
    )
    return organization is not None


async def _active_subscription_id_for_organization(
    session: AsyncSession,
    *,
    organization_id: str,
) -> str | None:
    return await session.scalar(
        select(OrganizationBillingSubscription.provider_subscription_id)
        .where(
            OrganizationBillingSubscription.organization_id == organization_id,
            OrganizationBillingSubscription.provider == "stripe",
            OrganizationBillingSubscription.status.in_(
                ["active", "trialing", "past_due"]
            ),
            OrganizationBillingSubscription.cancel_at_period_end.is_(False),
            OrganizationBillingSubscription.deleted_at.is_(None),
        )
        .order_by(OrganizationBillingSubscription.created_at.desc())
        .limit(1)
    )


async def _scheduled_cancellation_subscription_id_for_organization(
    session: AsyncSession,
    *,
    organization_id: str,
) -> str | None:
    return await session.scalar(
        select(OrganizationBillingSubscription.provider_subscription_id)
        .where(
            OrganizationBillingSubscription.organization_id == organization_id,
            OrganizationBillingSubscription.provider == "stripe",
            OrganizationBillingSubscription.status.in_(
                ["active", "trialing", "past_due"]
            ),
            OrganizationBillingSubscription.cancel_at_period_end.is_(True),
            OrganizationBillingSubscription.deleted_at.is_(None),
        )
        .order_by(OrganizationBillingSubscription.created_at.desc())
        .limit(1)
    )


async def _load_billing_subscription(
    session: AsyncSession,
    *,
    subscription_id: str,
) -> OrganizationBillingSubscription | None:
    return await session.scalar(
        select(OrganizationBillingSubscription).where(
            OrganizationBillingSubscription.provider == "stripe",
            OrganizationBillingSubscription.provider_subscription_id == subscription_id,
        )
    )


def _update_billing_subscription(
    subscription: OrganizationBillingSubscription,
    *,
    organization_id: str,
    status: str,
    cancel_at_period_end: bool,
    current_period_end: datetime | None,
    deleted: bool,
    preserve_cancellation_state: bool,
) -> None:
    existing_cancel_at_period_end = bool(subscription.cancel_at_period_end)
    subscription.organization_id = organization_id
    subscription.status = status
    subscription.cancel_at_period_end = (
        existing_cancel_at_period_end or cancel_at_period_end
        if preserve_cancellation_state
        else cancel_at_period_end
    )
    subscription.current_period_end = (
        subscription.current_period_end
        if preserve_cancellation_state and current_period_end is None
        else current_period_end
    )
    subscription.updated_at = datetime.now(tz=UTC)
    subscription.deleted_at = datetime.now(tz=UTC) if deleted else None


async def _upsert_billing_subscription(
    session: AsyncSession,
    *,
    organization_id: str,
    subscription_id: str,
    status: str,
    cancel_at_period_end: bool,
    current_period_end: datetime | None,
    deleted: bool = False,
    preserve_cancellation_state: bool = False,
) -> None:
    existing = await _load_billing_subscription(
        session,
        subscription_id=subscription_id,
    )
    if existing is not None and existing.deleted_at is not None and not deleted:
        return
    if existing is None:
        session.add(
            OrganizationBillingSubscription(
                id=generate_prefixed_id("obs"),
                organization_id=organization_id,
                provider="stripe",
                provider_subscription_id=subscription_id,
                status=status,
                cancel_at_period_end=cancel_at_period_end,
                current_period_end=current_period_end,
                deleted_at=datetime.now(tz=UTC) if deleted else None,
            )
        )
    else:
        _update_billing_subscription(
            existing,
            organization_id=organization_id,
            status=status,
            cancel_at_period_end=cancel_at_period_end,
            current_period_end=current_period_end,
            deleted=deleted,
            preserve_cancellation_state=preserve_cancellation_state,
        )
    await _ensure_pro_organization_concurrency_limit(
        session,
        organization_id=organization_id,
        status=status,
        deleted=deleted,
    )
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        existing = await _load_billing_subscription(
            session,
            subscription_id=subscription_id,
        )
        if existing is None:
            raise
        if existing.deleted_at is not None and not deleted:
            return
        _update_billing_subscription(
            existing,
            organization_id=organization_id,
            status=status,
            cancel_at_period_end=cancel_at_period_end,
            current_period_end=current_period_end,
            deleted=deleted,
            preserve_cancellation_state=preserve_cancellation_state,
        )
        await _ensure_pro_organization_concurrency_limit(
            session,
            organization_id=organization_id,
            status=status,
            deleted=deleted,
        )
        await session.commit()


async def _ensure_pro_organization_concurrency_limit(
    session: AsyncSession,
    *,
    organization_id: str,
    status: str = "active",
    deleted: bool = False,
    commit: bool = False,
) -> None:
    if deleted or status not in PRO_BILLING_SUBSCRIPTION_STATUSES:
        return
    organization = await session.get(
        Organization,
        organization_id,
        with_for_update=True,
    )
    if organization is None or organization.deleted_at is not None:
        return
    if organization.outstanding_message_limit < PRO_ORGANIZATION_CONCURRENCY_LIMIT:
        organization.outstanding_message_limit = PRO_ORGANIZATION_CONCURRENCY_LIMIT
        if commit:
            await session.commit()


async def _grant_monthly_subscription_credit(
    session: AsyncSession,
    *,
    organization_id: str,
    amount_usd: Decimal,
    invoice_id: str,
) -> bool:
    return await _grant_credit_once(
        session,
        organization_id=organization_id,
        amount_usd=amount_usd,
        grant_kind="subscription",
        source_type="stripe_invoice",
        source_id=invoice_id,
        note=f"Stripe monthly subscription: ${amount_usd:.2f} credits",
    )


async def _grant_credit_once(
    session: AsyncSession,
    *,
    organization_id: str,
    amount_usd: Decimal,
    grant_kind: str,
    source_type: str,
    source_id: str,
    note: str,
) -> bool:
    existing = await session.scalar(
        select(OrganizationCreditGrant.id).where(
            OrganizationCreditGrant.source_type == source_type,
            OrganizationCreditGrant.source_id == source_id,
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
            grant_kind=grant_kind,
            source_type=source_type,
            source_id=source_id,
            note=note,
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


def _amount_to_cents(amount_usd: Decimal) -> int:
    return int((normalize_credit_purchase_amount(amount_usd) * 100).to_integral_exact())


def _decode_stripe_subscription(subscription: Any) -> CanceledSubscription:
    subscription_id = _stripe_value(subscription, "id")
    if not isinstance(subscription_id, str):
        raise RuntimeError("Stripe subscription response is missing id.")
    status = _stripe_value(subscription, "status")
    return CanceledSubscription(
        id=subscription_id,
        status=status if isinstance(status, str) else "unknown",
        cancel_at_period_end=bool(_stripe_value(subscription, "cancel_at_period_end")),
        current_period_end=_datetime_from_unix(
            _stripe_value(subscription, "current_period_end")
        ),
    )


def _datetime_from_unix(value: Any) -> datetime | None:
    if isinstance(value, int | float):
        return datetime.fromtimestamp(value, tz=UTC)
    return None


def _subscription_invoice_subscription_id(obj: Any) -> str | None:
    if not isinstance(obj, dict):
        return None
    candidates = [
        obj.get("subscription"),
        _nested_dict(obj, "subscription_details", "subscription"),
        _nested_dict(obj, "parent", "subscription_details", "subscription"),
    ]
    for candidate in candidates:
        if isinstance(candidate, str):
            return candidate
    return None


def _subscription_invoice_metadata(obj: Any) -> dict[str, Any] | None:
    if not isinstance(obj, dict):
        return None
    candidates = [
        obj.get("metadata"),
        _nested_dict(obj, "subscription_details", "metadata"),
        _nested_dict(obj, "parent", "subscription_details", "metadata"),
    ]
    line_items = _nested_dict(obj, "lines", "data")
    if isinstance(line_items, list):
        candidates.extend(
            item.get("metadata") for item in line_items if isinstance(item, dict)
        )
    for candidate in candidates:
        if (
            isinstance(candidate, dict)
            and candidate.get("billing_kind") == _BILLING_KIND_MONTHLY_SUBSCRIPTION
        ):
            return candidate
    return None


def _nested_dict(obj: dict[str, Any], *keys: str) -> Any:
    current: Any = obj
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def _stripe_value(obj: Any, key: str) -> Any:
    if isinstance(obj, dict):
        return obj.get(key)
    return getattr(obj, key, None)


def _is_duplicate_credit_source_error(exc: IntegrityError) -> bool:
    message = str(exc.orig).lower()
    return (
        "uq_organization_credit_grants_stripe_checkout_session" in message
        or "uq_organization_credit_grants_stripe_invoice" in message
        or ("source_type" in message and "source_id" in message and "unique" in message)
    )
