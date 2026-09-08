"""OIDC-authenticated Cloud Tasks billing handlers."""

from __future__ import annotations

from agent_host.application import RoutingBillingService
from agent_host.contracts import RoutingBillingFinalizationPayload
from agent_host.db import (
    BillingRecordConflictError,
    OrganizationBillingStateNotFoundError,
    release_routing_request_lease,
)
from agent_host.observability import capture_exception
from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies import (
    get_app_settings,
    get_billing_task_oidc_verifier,
    get_db_session,
    get_routing_billing_service,
    require_internal_token,
)
from app.settings import Settings
from app.task_oidc import BillingTaskOidcVerifier, TaskOidcAuthenticationError

FINALIZATION_TASK_PATH = "/internal/tasks/routing-billing/finalize"

router = APIRouter(tags=["internal-routing-billing-tasks"])


async def _require_task_identity(
    *,
    authorization: str | None,
    expected_path: str,
    verifier: BillingTaskOidcVerifier | None,
) -> None:
    if verifier is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Billing task identity verification is not configured.",
        )
    try:
        await verifier.verify(authorization, expected_path=expected_path)
    except TaskOidcAuthenticationError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid billing task identity.",
        ) from exc


@router.post(FINALIZATION_TASK_PATH, status_code=status.HTTP_204_NO_CONTENT)
async def finalize_routing_billing_task(
    payload: RoutingBillingFinalizationPayload,
    authorization: str | None = Header(default=None, alias="Authorization"),
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    verifier: BillingTaskOidcVerifier | None = Depends(get_billing_task_oidc_verifier),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_db_session),
    billing: RoutingBillingService = Depends(get_routing_billing_service),
) -> Response:
    # Cloud Tasks delivers with an OIDC identity. When its enqueue is exhausted,
    # routing delivers the same idempotent payload directly under the internal
    # token so the lease and the charge do not wait for the sweep.
    if internal_token is not None:
        require_internal_token(settings, internal_token)
    else:
        await _require_task_identity(
            authorization=authorization,
            expected_path=FINALIZATION_TASK_PATH,
            verifier=verifier,
        )
    try:
        await billing.finalize(session, payload)
    except (BillingRecordConflictError, ValueError) as exc:
        # Retrying deterministic facts cannot repair them, and the request is
        # over either way: free its concurrency slot now rather than at the
        # lease TTL. The routing report remains available to reconciliation.
        await session.rollback()
        lease_released = False
        # Only savings_v1 admissions hold a lease, and only organizations with
        # billing state can. Never let the acknowledgement itself fail.
        if payload.billing_policy_version == "savings_v1":
            try:
                lease_released = await release_routing_request_lease(
                    session,
                    organization_id=payload.organization_id,
                    request_id=payload.request_id,
                )
                await session.commit()
            except OrganizationBillingStateNotFoundError:
                await session.rollback()
        capture_exception(
            exc,
            operation="billing.task_finalization_rejected",
            context={
                "request_id": payload.request_id,
                "organization_id": payload.organization_id,
                "lease_released": lease_released,
            },
        )
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
