"""Stripe-backed billing routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    BillingService,
    OrganizationAccessError,
    OrganizationNotFoundError,
    OrganizationService,
)
from agent_host.contracts import (
    CancelSubscriptionResponseBody,
    CreateCreditCheckoutSessionPayload,
    CreateCreditCheckoutSessionResponseBody,
    CreateSubscriptionCheckoutSessionResponseBody,
    CreditPurchaseConfigResponseBody,
    ResumeSubscriptionResponseBody,
)
from app.dependencies import (
    get_billing_service,
    get_current_user_id,
    get_db_session,
    get_organization_service,
)

router = APIRouter(prefix="/billing", tags=["billing"])


@router.get("/credit-purchase-config", response_model=CreditPurchaseConfigResponseBody)
async def get_credit_purchase_config(
    billing_service: BillingService = Depends(get_billing_service),
) -> CreditPurchaseConfigResponseBody:
    """Return credit purchase limits for the dashboard."""
    return CreditPurchaseConfigResponseBody(
        minimum_amount_usd=billing_service.minimum_purchase_usd,
        maximum_amount_usd=billing_service.maximum_purchase_usd,
        monthly_subscription_credit_usd=billing_service.monthly_subscription_credit_usd,
    )


@router.post(
    "/organizations/{organization_id}/checkout-sessions",
    response_model=CreateCreditCheckoutSessionResponseBody,
    status_code=status.HTTP_201_CREATED,
)
async def create_credit_checkout_session(
    organization_id: str,
    payload: CreateCreditCheckoutSessionPayload,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    organization_service: OrganizationService = Depends(get_organization_service),
    billing_service: BillingService = Depends(get_billing_service),
) -> CreateCreditCheckoutSessionResponseBody:
    """Create a Stripe Checkout session to buy credits for an organization."""
    try:
        await organization_service.require_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        checkout = await billing_service.create_checkout_session(
            organization_id=organization_id,
            amount_usd=payload.amount_usd,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OrganizationAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return CreateCreditCheckoutSessionResponseBody(
        checkout_session_id=checkout.id,
        checkout_url=checkout.url,
    )


@router.post(
    "/organizations/{organization_id}/subscription-checkout-sessions",
    response_model=CreateSubscriptionCheckoutSessionResponseBody,
    status_code=status.HTTP_201_CREATED,
)
async def create_subscription_checkout_session(
    organization_id: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    organization_service: OrganizationService = Depends(get_organization_service),
    billing_service: BillingService = Depends(get_billing_service),
) -> CreateSubscriptionCheckoutSessionResponseBody:
    """Create a Stripe Checkout session for a monthly credit subscription."""
    try:
        await organization_service.require_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        checkout = await billing_service.create_subscription_checkout_session(
            session,
            organization_id=organization_id,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OrganizationAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return CreateSubscriptionCheckoutSessionResponseBody(
        checkout_session_id=checkout.id,
        checkout_url=checkout.url,
    )


@router.post(
    "/organizations/{organization_id}/subscription/cancel",
    response_model=CancelSubscriptionResponseBody,
)
async def cancel_subscription(
    organization_id: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    organization_service: OrganizationService = Depends(get_organization_service),
    billing_service: BillingService = Depends(get_billing_service),
) -> CancelSubscriptionResponseBody:
    """Schedule cancellation for an organization's monthly credit subscription."""
    try:
        await organization_service.require_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        canceled = await billing_service.cancel_subscription(
            session,
            organization_id=organization_id,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OrganizationAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return CancelSubscriptionResponseBody(
        subscription_id=canceled.id,
        status=canceled.status,
        cancel_at_period_end=canceled.cancel_at_period_end,
    )


@router.post(
    "/organizations/{organization_id}/subscription/resume",
    response_model=ResumeSubscriptionResponseBody,
)
async def resume_subscription(
    organization_id: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    organization_service: OrganizationService = Depends(get_organization_service),
    billing_service: BillingService = Depends(get_billing_service),
) -> ResumeSubscriptionResponseBody:
    """Undo a scheduled cancellation for an organization's monthly credit subscription."""
    try:
        await organization_service.require_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        resumed = await billing_service.resume_subscription(
            session,
            organization_id=organization_id,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OrganizationAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return ResumeSubscriptionResponseBody(
        subscription_id=resumed.id,
        status=resumed.status,
        cancel_at_period_end=resumed.cancel_at_period_end,
    )


@router.post("/stripe/webhook")
async def stripe_webhook(
    request: Request,
    stripe_signature: str | None = Header(default=None, alias="Stripe-Signature"),
    session: AsyncSession = Depends(get_db_session),
    billing_service: BillingService = Depends(get_billing_service),
) -> dict[str, bool]:
    """Receive Stripe webhooks and grant credits for paid Checkout sessions."""
    if stripe_signature is None:
        raise HTTPException(status_code=400, detail="Missing Stripe-Signature header.")
    payload = await request.body()
    try:
        credited = await billing_service.handle_stripe_webhook(
            session,
            payload=payload,
            signature=stripe_signature,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"received": True, "credited": credited}
