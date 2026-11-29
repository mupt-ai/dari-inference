"""Dari Link billing: an organization pays each month for every user connected
to its apps beyond the first 100, once per user however many plans or accounts
they connected. A platform admin can give an organization other terms: more
free users, or another price.

Stripe holds a $0 monthly subscription and the card. When Stripe drafts each
renewal invoice, the webhook adds one line: the users with a connection live
at any point in the period that just ended, less the free ones. A subscription
that ends gets a last invoice for its final, partial period.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts.helpers.datetimes import normalize_utc
from agent_host.db import LinkApp, LinkBilling, LinkGrant, Organization

from .constants import LINK_FREE_USERS_PER_MONTH, LINK_USER_MONTHLY_USD
from .stripe_client import (
    BILLING_KIND_LINK_USERS,
    LinkSubscription,
    StripeCheckoutClient,
    datetime_from_unix,
    decode_link_subscription,
)

# How many months of users the console charts, this one included.
_HISTORY_MONTHS = 12

# Stripe states in which the subscription still bills.
_LIVE_STATUSES = frozenset({"active", "trialing", "past_due", "unpaid"})


@dataclass(frozen=True, slots=True)
class LinkTerms:
    """What an organization pays for Link: each month's users beyond
    ``free_users``, at ``price_per_user_usd`` each."""

    free_users: int
    price_per_user_usd: Decimal

    def billed_users(self, users: int) -> int:
        """The users a period is charged for: all but the free ones."""
        return max(0, users - self.free_users)


def link_terms(billing: LinkBilling | None) -> LinkTerms:
    """The organization's terms: any a platform admin set, else the standard."""
    free_users = billing.free_users_per_month if billing is not None else None
    price = billing.price_per_user_usd if billing is not None else None
    return LinkTerms(
        free_users=LINK_FREE_USERS_PER_MONTH if free_users is None else free_users,
        price_per_user_usd=LINK_USER_MONTHLY_USD if price is None else price,
    )


@dataclass(frozen=True, slots=True)
class LinkMonth:
    """The users connected in one UTC calendar month."""

    month: date
    users: int


@dataclass(frozen=True, slots=True)
class LinkBillingState:
    """An organization's Link billing, its users so far this period, and its
    users in each recent month, oldest first."""

    billing: LinkBilling | None
    terms: LinkTerms
    since: datetime
    users: int
    months: list[LinkMonth]

    @property
    def estimated_usd(self) -> Decimal:
        return self.terms.price_per_user_usd * self.terms.billed_users(self.users)


async def link_users(
    session: AsyncSession, *, organization_id: str, start: datetime, end: datetime
) -> int:
    """The users with a connection to the organization's apps live at any point
    in ``[start, end)``: one each, however many connections or plans."""
    return int(
        await session.scalar(
            select(func.count(func.distinct(LinkGrant.user_id)))
            .join(LinkApp, LinkApp.id == LinkGrant.app_id)
            .where(
                LinkApp.organization_id == organization_id,
                LinkGrant.created_at < end,
                or_(LinkGrant.revoked_at.is_(None), LinkGrant.revoked_at >= start),
            )
        )
        or 0
    )


def _live(billing: LinkBilling | None) -> LinkBilling | None:
    return billing if billing is not None and billing.status in _LIVE_STATUSES else None


async def link_billing_state(
    session: AsyncSession, *, organization_id: str, now: datetime | None = None
) -> LinkBillingState:
    """The organization's live Link billing, if any, and the users it is billed
    for so far: since its period began, else since the month began."""
    now = now or datetime.now(tz=UTC)
    row = await session.get(LinkBilling, organization_id)
    billing = _live(row)
    since = (
        normalize_utc(billing.current_period_start)
        if billing is not None and billing.current_period_start is not None
        else now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    )
    users = await link_users(
        session, organization_id=organization_id, start=since, end=now
    )
    return LinkBillingState(
        billing=billing,
        terms=link_terms(row),
        since=since,
        users=users,
        months=await _recent_months(session, organization_id=organization_id, now=now),
    )


def _month_start(year: int, month: int) -> datetime:
    """The first of a month, counting months past December into later years."""
    return datetime(year + (month - 1) // 12, (month - 1) % 12 + 1, 1, tzinfo=UTC)


async def _recent_months(
    session: AsyncSession, *, organization_id: str, now: datetime
) -> list[LinkMonth]:
    months = []
    for back in range(_HISTORY_MONTHS - 1, -1, -1):
        start = _month_start(now.year, now.month - back)
        end = min(_month_start(now.year, now.month - back + 1), now)
        users = await link_users(
            session, organization_id=organization_id, start=start, end=end
        )
        months.append(LinkMonth(month=start.date(), users=users))
    return months


async def start_link_checkout(
    session: AsyncSession,
    *,
    stripe: StripeCheckoutClient,
    organization_id: str,
    success_url: str,
    cancel_url: str,
) -> str:
    """A Stripe Checkout URL that saves a card and starts Link billing."""
    billing = await session.get(LinkBilling, organization_id)
    if _live(billing) is not None:
        raise ValueError("This organization already pays for Dari Link.")
    terms = link_terms(billing)
    checkout = await asyncio.to_thread(
        stripe.create_link_checkout_session,
        organization_id=organization_id,
        free_users=terms.free_users,
        price_per_user_usd=terms.price_per_user_usd,
        success_url=success_url,
        cancel_url=cancel_url,
    )
    return checkout.url


async def set_link_cancel_at_period_end(
    session: AsyncSession,
    *,
    stripe: StripeCheckoutClient,
    organization_id: str,
    cancel_at_period_end: bool,
) -> None:
    """Schedule Link billing to end with its period, or undo that."""
    billing = _live(await session.get(LinkBilling, organization_id))
    if billing is None or billing.stripe_subscription_id is None:
        raise ValueError("This organization does not pay for Dari Link.")
    subscription = await asyncio.to_thread(
        stripe.set_link_cancel_at_period_end,
        subscription_id=billing.stripe_subscription_id,
        cancel_at_period_end=cancel_at_period_end,
    )
    _mirror(billing, subscription)
    await session.commit()


async def set_link_terms(
    session: AsyncSession,
    *,
    organization_id: str,
    free_users_per_month: int | None,
    price_per_user_usd: Decimal | None,
) -> LinkBilling:
    """Give an organization its own terms; None keeps the standard one. They
    apply to each invoice from now on, including this period's."""
    if await session.get(Organization, organization_id) is None:
        raise LookupError("Organization not found.")
    billing = await session.get(LinkBilling, organization_id)
    if billing is None:
        billing = LinkBilling(organization_id=organization_id)
        session.add(billing)
    billing.free_users_per_month = free_users_per_month
    billing.price_per_user_usd = price_per_user_usd
    await session.commit()
    return billing


def link_metadata(obj: Any) -> dict[str, Any] | None:
    """The Link billing metadata of a webhook event's object, if it is Link's:
    a Checkout session, a subscription, or a subscription's invoice."""
    if not isinstance(obj, dict):
        return None
    # An invoice carries its subscription's metadata under ``parent`` since
    # Stripe API 2025-03-31, and at the top level before.
    parent = obj.get("parent")
    details = [
        parent.get("subscription_details") if isinstance(parent, dict) else None,
        obj.get("subscription_details"),
    ]
    for candidate in (
        obj.get("metadata"),
        *(detail.get("metadata") for detail in details if isinstance(detail, dict)),
    ):
        if (
            isinstance(candidate, dict)
            and candidate.get("billing_kind") == BILLING_KIND_LINK_USERS
        ):
            return candidate
    return None


async def handle_link_event(
    session: AsyncSession,
    *,
    stripe: StripeCheckoutClient,
    event_type: str,
    obj: dict[str, Any],
    metadata: dict[str, Any],
) -> bool:
    """Act on a Link billing webhook; whether it changed anything."""
    organization_id = metadata.get("organization_id")
    if not isinstance(organization_id, str):
        return False
    if event_type == "checkout.session.completed":
        return await _subscribed(
            session, stripe=stripe, organization_id=organization_id, obj=obj
        )
    if event_type == "invoice.created":
        return await _bill_renewal(
            session, stripe=stripe, organization_id=organization_id, obj=obj
        )
    if event_type in {"customer.subscription.updated", "customer.subscription.deleted"}:
        return await _subscription_changed(
            session,
            stripe=stripe,
            organization_id=organization_id,
            obj=obj,
            ended=event_type == "customer.subscription.deleted",
        )
    return False


async def _subscribed(
    session: AsyncSession,
    *,
    stripe: StripeCheckoutClient,
    organization_id: str,
    obj: dict[str, Any],
) -> bool:
    subscription_id = obj.get("subscription")
    if obj.get("status") != "complete" or not isinstance(subscription_id, str):
        return False
    if await session.get(Organization, organization_id) is None:
        return False
    subscription = await asyncio.to_thread(
        stripe.get_link_subscription, subscription_id=subscription_id
    )
    billing = await session.get(LinkBilling, organization_id)
    current = _live(billing)
    if current is not None and current.stripe_subscription_id != subscription.id:
        # A second Checkout finished while the first subscription still bills:
        # end the new one so its users are not billed twice.
        await asyncio.to_thread(
            stripe.set_link_cancel_at_period_end,
            subscription_id=subscription.id,
            cancel_at_period_end=True,
        )
        return False
    if billing is None:
        billing = LinkBilling(organization_id=organization_id)
        session.add(billing)
    # Subscribing again replaces the ended subscription.
    billing.stripe_subscription_id = subscription.id
    _mirror(billing, subscription)
    await session.commit()
    return True


async def _bill_renewal(
    session: AsyncSession,
    *,
    stripe: StripeCheckoutClient,
    organization_id: str,
    obj: dict[str, Any],
) -> bool:
    """Add the period that just ended's users to its renewal invoice, which
    Stripe keeps a draft until this webhook succeeds."""
    invoice_id, customer_id = obj.get("id"), obj.get("customer")
    start = datetime_from_unix(obj.get("period_start"))
    end = datetime_from_unix(obj.get("period_end"))
    if (
        obj.get("billing_reason") != "subscription_cycle"
        or obj.get("status") != "draft"
        or not isinstance(invoice_id, str)
        or not isinstance(customer_id, str)
        or start is None
        or end is None
    ):
        return False
    terms = link_terms(await session.get(LinkBilling, organization_id))
    users = terms.billed_users(
        await link_users(session, organization_id=organization_id, start=start, end=end)
    )
    if users == 0 or terms.price_per_user_usd == 0:
        return False
    return await asyncio.to_thread(
        stripe.add_link_users_to_invoice,
        invoice_id=invoice_id,
        customer_id=customer_id,
        users=users,
        free_users=terms.free_users,
        price_per_user_usd=terms.price_per_user_usd,
        period_start=start,
        period_end=end,
    )


async def _subscription_changed(
    session: AsyncSession,
    *,
    stripe: StripeCheckoutClient,
    organization_id: str,
    obj: dict[str, Any],
    ended: bool,
) -> bool:
    subscription = decode_link_subscription(obj)
    billing = await session.get(LinkBilling, organization_id)
    # Only the organization's current subscription is mirrored; an ended one
    # it has since replaced is not.
    if billing is None or billing.stripe_subscription_id != subscription.id:
        return False
    if ended and billing.status != "canceled":
        await _bill_final_period(
            session,
            stripe=stripe,
            organization_id=organization_id,
            billing=billing,
            obj=obj,
        )
    _mirror(billing, subscription)
    await session.commit()
    return True


async def _bill_final_period(
    session: AsyncSession,
    *,
    stripe: StripeCheckoutClient,
    organization_id: str,
    billing: LinkBilling,
    obj: dict[str, Any],
) -> None:
    customer_id = obj.get("customer")
    payment_method_id = obj.get("default_payment_method")
    start = normalize_utc(billing.current_period_start)
    end = datetime_from_unix(obj.get("ended_at")) or datetime.now(tz=UTC)
    subscription_id = billing.stripe_subscription_id
    if not isinstance(customer_id, str) or start is None or subscription_id is None:
        return
    terms = link_terms(billing)
    users = terms.billed_users(
        await link_users(session, organization_id=organization_id, start=start, end=end)
    )
    if users == 0 or terms.price_per_user_usd == 0:
        return
    await asyncio.to_thread(
        stripe.invoice_link_users,
        subscription_id=subscription_id,
        customer_id=customer_id,
        payment_method_id=(
            payment_method_id if isinstance(payment_method_id, str) else None
        ),
        users=users,
        free_users=terms.free_users,
        price_per_user_usd=terms.price_per_user_usd,
        period_start=start,
        period_end=end,
    )


def _mirror(billing: LinkBilling, subscription: LinkSubscription) -> None:
    billing.status = subscription.status
    billing.cancel_at_period_end = subscription.cancel_at_period_end
    if subscription.current_period_start is not None:
        billing.current_period_start = subscription.current_period_start
    if subscription.current_period_end is not None:
        billing.current_period_end = subscription.current_period_end
