"""Credit purchase and Pro subscription billing use cases."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.db import (
    Organization,
    OrganizationBillingSubscription,
    OrganizationCreditGrant,
)
from agent_host.domain import generate_prefixed_id

from .link_billing import handle_link_event, link_metadata
from .constants import (
    MONTHLY_SUBSCRIPTION_CREDIT_USD,
    PRO_BILLING_SUBSCRIPTION_STATUSES,
)
from .stripe_client import (
    BILLING_KIND_CREDIT_PURCHASE,
    BILLING_KIND_MONTHLY_SUBSCRIPTION,
    CreatedCheckoutSession,
    StripeCheckoutClient,
    StripeSubscription,
    datetime_from_unix,
)


MINIMUM_CREDIT_PURCHASE_USD = Decimal("5.00")
MAXIMUM_CREDIT_PURCHASE_USD = Decimal("500.00")
_CENTS = Decimal("0.01")
_CREDIT_SCALE = Decimal("0.0000000001")

logger = logging.getLogger(__name__)


class BillingService:
    """Create Stripe Checkout sessions and convert paid sessions into credits."""

    def __init__(
        self,
        *,
        stripe_client: StripeCheckoutClient | None,
        web_app_url: str | None,
        monthly_subscription_price_id: str | None = None,
        complimentary_coupon_id: str | None = None,
    ) -> None:
        self._stripe_client = stripe_client
        self._web_app_url = web_app_url.rstrip("/") if web_app_url else None
        self._monthly_subscription_price_id = monthly_subscription_price_id
        self._complimentary_coupon_id = complimentary_coupon_id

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
        client = self.require_stripe()
        if self._web_app_url is None:
            raise RuntimeError("DARI_WEB_APP_URL is required for Stripe Checkout.")
        normalized_amount = normalize_credit_purchase_amount(amount_usd)
        success_url = f"{self._web_app_url}/usage?checkout=success"
        cancel_url = f"{self._web_app_url}/usage?checkout=cancelled"
        return await asyncio.to_thread(
            client.create_checkout_session,
            organization_id=organization_id,
            amount_usd=normalized_amount,
            success_url=success_url,
            cancel_url=cancel_url,
        )

    async def create_subscription_checkout_session(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
    ) -> CreatedCheckoutSession:
        client = self.require_stripe()
        if self._web_app_url is None:
            raise RuntimeError("DARI_WEB_APP_URL is required for Stripe Checkout.")
        if self._monthly_subscription_price_id is None:
            raise RuntimeError(
                "STRIPE_MONTHLY_SUBSCRIPTION_PRICE_ID is required for subscription Checkout."
            )
        if (
            await self._find_subscription(session, organization_id=organization_id)
            is not None
        ):
            raise ValueError("This organization already has an active Pro plan.")
        return await asyncio.to_thread(
            client.create_subscription_checkout_session,
            organization_id=organization_id,
            price_id=self._monthly_subscription_price_id,
            amount_usd=MONTHLY_SUBSCRIPTION_CREDIT_USD,
            success_url=f"{self._web_app_url}/usage?checkout=subscription_success",
            cancel_url=f"{self._web_app_url}/usage?checkout=subscription_cancelled",
        )

    async def grant_complimentary_pro(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
    ) -> StripeSubscription:
        """Put an organization on Pro without charging it.

        A card-backed subscription gets the 100% coupon and keeps its card;
        an organization without one gets a $0 subscription. Either way Stripe
        keeps issuing invoices, so credits arrive through the same webhook as
        paid Pro.
        """
        client = self.require_stripe()
        if self._monthly_subscription_price_id is None:
            raise RuntimeError(
                "STRIPE_MONTHLY_SUBSCRIPTION_PRICE_ID is required for complimentary Pro."
            )
        if self._complimentary_coupon_id is None:
            raise RuntimeError(
                "STRIPE_COMPLIMENTARY_COUPON_ID is required for complimentary Pro."
            )
        if not await _billable_organization_exists(
            session, organization_id=organization_id
        ):
            raise LookupError(f"Unknown organization {organization_id!r}.")
        current = await self._find_subscription(
            session, organization_id=organization_id
        )
        if current is None:
            granted = await asyncio.to_thread(
                client.create_complimentary_subscription,
                organization_id=organization_id,
                price_id=self._monthly_subscription_price_id,
                coupon_id=self._complimentary_coupon_id,
                amount_usd=MONTHLY_SUBSCRIPTION_CREDIT_USD,
            )
        else:
            granted = await asyncio.to_thread(
                client.apply_complimentary_coupon,
                subscription_id=current.id,
                coupon_id=self._complimentary_coupon_id,
            )
        await _record_subscription(
            session, organization_id=organization_id, subscription=granted
        )
        return granted

    async def revoke_complimentary_pro(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
    ) -> StripeSubscription:
        """Take complimentary Pro away; a card-backed subscription resumes charging."""
        client = self.require_stripe()
        if not await _billable_organization_exists(
            session, organization_id=organization_id
        ):
            raise LookupError(f"Unknown organization {organization_id!r}.")
        current = await self._find_subscription(
            session, organization_id=organization_id
        )
        if current is None or not current.complimentary:
            raise ValueError("This organization does not have complimentary Pro.")
        revoked = await asyncio.to_thread(
            client.revoke_complimentary_subscription,
            subscription_id=current.id,
        )
        await _record_subscription(
            session, organization_id=organization_id, subscription=revoked
        )
        return revoked

    async def cancel_subscription(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
    ) -> StripeSubscription:
        client = self.require_stripe()
        current = await self._find_subscription(
            session, organization_id=organization_id
        )
        if current is None:
            raise ValueError("This organization does not have an active Pro plan.")
        canceled = await asyncio.to_thread(
            client.cancel_subscription,
            subscription_id=current.id,
        )
        await _record_subscription(
            session, organization_id=organization_id, subscription=canceled
        )
        return canceled

    async def resume_subscription(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
    ) -> StripeSubscription:
        client = self.require_stripe()
        current = await self._find_subscription(
            session, organization_id=organization_id
        )
        if current is None or not current.cancel_at_period_end:
            raise ValueError(
                "This organization does not have a scheduled Pro cancellation."
            )
        resumed = await asyncio.to_thread(
            client.resume_subscription,
            subscription_id=current.id,
        )
        await _record_subscription(
            session, organization_id=organization_id, subscription=resumed
        )
        return resumed

    async def _retire_complimentary_subscription_superseded_by(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
        paid_subscription_id: str,
    ) -> None:
        """A paid checkout can finish after a comp was granted: the checkout
        guard only runs when the session is created, and the page stays open
        for a day. The org chose to pay, so the comped subscription ends at
        its period end. Ending it rather than revoking it matters for a
        card-backed comp: revoking would strip the coupon and leave two
        subscriptions billing."""
        comp = await _other_live_complimentary_subscription(
            session,
            organization_id=organization_id,
            exclude_subscription_id=paid_subscription_id,
        )
        if comp is None or comp.cancel_at_period_end:
            return
        ended = await asyncio.to_thread(
            self.require_stripe().cancel_subscription,
            subscription_id=comp.provider_subscription_id,
        )
        await _record_subscription(
            session, organization_id=organization_id, subscription=ended
        )

    def require_stripe(self) -> StripeCheckoutClient:
        if self._stripe_client is None:
            raise RuntimeError("Stripe billing is not configured.")
        return self._stripe_client

    async def _find_subscription(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
    ) -> StripeSubscription | None:
        """The organization's live subscription: our row first, then Stripe."""
        row = await _active_subscription_for_organization(
            session, organization_id=organization_id
        )
        if row is not None:
            return StripeSubscription(
                id=row.provider_subscription_id,
                status=row.status,
                cancel_at_period_end=row.cancel_at_period_end,
                current_period_end=row.current_period_end,
                complimentary=row.complimentary,
            )
        found = await asyncio.to_thread(
            self.require_stripe().find_active_subscription_for_organization,
            organization_id=organization_id,
        )
        if found is not None:
            await _record_subscription(
                session, organization_id=organization_id, subscription=found
            )
        return found

    async def handle_stripe_webhook(
        self,
        session: AsyncSession,
        *,
        payload: bytes,
        signature: str,
    ) -> bool:
        event = self.require_stripe().parse_webhook_event(
            payload=payload,
            signature=signature,
        )
        event_type = event.get("type")
        obj = event.get("data", {}).get("object")
        metadata = link_metadata(obj)
        if metadata is not None and isinstance(event_type, str):
            return await handle_link_event(
                session,
                stripe=self.require_stripe(),
                event_type=event_type,
                obj=obj,
                metadata=metadata,
            )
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
        billing_kind = metadata.get("billing_kind") or BILLING_KIND_CREDIT_PURCHASE
        organization_id = metadata.get("organization_id")
        amount_raw = metadata.get("credit_amount_usd")
        if not isinstance(organization_id, str) or amount_raw is None:
            raise ValueError("Stripe checkout session webhook has invalid metadata.")
        if billing_kind == BILLING_KIND_CREDIT_PURCHASE:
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
        if billing_kind == BILLING_KIND_MONTHLY_SUBSCRIPTION:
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
                    complimentary=False,
                    preserve_subscription_state=True,
                )
                await self._retire_complimentary_subscription_superseded_by(
                    session,
                    organization_id=organization_id,
                    paid_subscription_id=subscription_id,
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
        if metadata.get("billing_kind") != BILLING_KIND_MONTHLY_SUBSCRIPTION:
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
                complimentary=metadata.get("complimentary") == "true",
                preserve_subscription_state=True,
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
        if metadata.get("billing_kind") != BILLING_KIND_MONTHLY_SUBSCRIPTION:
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
            current_period_end=datetime_from_unix(obj.get("current_period_end")),
            deleted=event.get("type") == "customer.subscription.deleted",
            complimentary=metadata.get("complimentary") == "true",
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


async def _active_subscription_for_organization(
    session: AsyncSession,
    *,
    organization_id: str,
) -> OrganizationBillingSubscription | None:
    """The newest row that puts the organization on Pro, whatever its cancellation state."""
    return await session.scalar(
        select(OrganizationBillingSubscription)
        .where(
            OrganizationBillingSubscription.organization_id == organization_id,
            OrganizationBillingSubscription.provider == "stripe",
            OrganizationBillingSubscription.status.in_(
                PRO_BILLING_SUBSCRIPTION_STATUSES
            ),
            OrganizationBillingSubscription.deleted_at.is_(None),
        )
        .order_by(OrganizationBillingSubscription.created_at.desc())
        .limit(1)
    )


async def _other_live_complimentary_subscription(
    session: AsyncSession,
    *,
    organization_id: str,
    exclude_subscription_id: str,
) -> OrganizationBillingSubscription | None:
    return await session.scalar(
        select(OrganizationBillingSubscription).where(
            OrganizationBillingSubscription.organization_id == organization_id,
            OrganizationBillingSubscription.provider == "stripe",
            OrganizationBillingSubscription.provider_subscription_id
            != exclude_subscription_id,
            OrganizationBillingSubscription.complimentary.is_(True),
            OrganizationBillingSubscription.status.in_(
                PRO_BILLING_SUBSCRIPTION_STATUSES
            ),
            OrganizationBillingSubscription.deleted_at.is_(None),
        )
    )


async def _record_subscription(
    session: AsyncSession,
    *,
    organization_id: str,
    subscription: StripeSubscription,
) -> None:
    """Mirror what Stripe just told us about a subscription."""
    await _upsert_billing_subscription(
        session,
        organization_id=organization_id,
        subscription_id=subscription.id,
        status=subscription.status,
        cancel_at_period_end=subscription.cancel_at_period_end,
        current_period_end=subscription.current_period_end,
        complimentary=subscription.complimentary,
        deleted=subscription.status == "canceled",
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
    complimentary: bool,
    deleted: bool,
    preserve_subscription_state: bool,
) -> None:
    # Invoice and checkout events prove the subscription exists and is paid,
    # not what its cancellation or complimentary state is. Only subscription
    # events and our own Stripe calls overwrite those.
    existing_cancel_at_period_end = bool(subscription.cancel_at_period_end)
    subscription.organization_id = organization_id
    subscription.status = status
    if not preserve_subscription_state:
        subscription.complimentary = complimentary
    subscription.cancel_at_period_end = (
        existing_cancel_at_period_end or cancel_at_period_end
        if preserve_subscription_state
        else cancel_at_period_end
    )
    subscription.current_period_end = (
        subscription.current_period_end
        if preserve_subscription_state and current_period_end is None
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
    complimentary: bool,
    deleted: bool = False,
    preserve_subscription_state: bool = False,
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
                complimentary=complimentary,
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
            preserve_subscription_state=preserve_subscription_state,
            complimentary=complimentary,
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
            preserve_subscription_state=preserve_subscription_state,
            complimentary=complimentary,
        )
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
            and candidate.get("billing_kind") == BILLING_KIND_MONTHLY_SUBSCRIPTION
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


def _is_duplicate_credit_source_error(exc: IntegrityError) -> bool:
    message = str(exc.orig).lower()
    return (
        "uq_organization_credit_grants_stripe_checkout_session" in message
        or "uq_organization_credit_grants_stripe_invoice" in message
        or ("source_type" in message and "source_id" in message and "unique" in message)
    )
