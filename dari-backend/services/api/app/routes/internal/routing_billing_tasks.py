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
from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from pydantic import ValidationError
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


async def _acknowledge_rejection(
    session: AsyncSession,
    exc: Exception,
    *,
    organization_id: str | None,
    request_id: str | None,
    billing_policy_version: str | None,
) -> Response:
    """Acknowledge facts that retrying cannot repair, and free the lease now.

    The request is over either way, so its concurrency slot must not wait for
    the lease TTL. Only savings admissions hold a lease, and only organizations
    with billing state can; the acknowledgement itself never fails.
    """
    await session.rollback()
    lease_released = False
    if (
        billing_policy_version not in (None, "legacy")
        and organization_id is not None
        and request_id is not None
    ):
        try:
            lease_released = await release_routing_request_lease(
                session,
                organization_id=organization_id,
                request_id=request_id,
            )
            await session.commit()
        except OrganizationBillingStateNotFoundError:
            await session.rollback()
    capture_exception(
        exc,
        operation="billing.task_finalization_rejected",
        context={
            "request_id": request_id,
            "organization_id": organization_id,
            "lease_released": lease_released,
        },
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


async def _read_json_object(request: Request) -> dict[str, object] | None:
    try:
        body = await request.json()
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


def _identity_field(body: dict[str, object] | None, key: str) -> str | None:
    value = None if body is None else body.get(key)
    return value if isinstance(value, str) and value else None


@router.post(FINALIZATION_TASK_PATH, status_code=status.HTTP_204_NO_CONTENT)
async def finalize_routing_billing_task(
    request: Request,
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
    # The body is validated here rather than by the framework so a payload
    # that fails the contract is acknowledged and reported like any other
    # deterministic rejection, instead of drawing Cloud Tasks retries.
    body = await _read_json_object(request)
    try:
        payload = RoutingBillingFinalizationPayload.model_validate(body)
    except ValidationError as exc:
        return await _acknowledge_rejection(
            session,
            exc,
            organization_id=_identity_field(body, "organization_id"),
            request_id=_identity_field(body, "request_id"),
            billing_policy_version=_identity_field(body, "billing_policy_version"),
        )
    try:
        await billing.finalize(session, payload)
    except (BillingRecordConflictError, ValueError) as exc:
        return await _acknowledge_rejection(
            session,
            exc,
            organization_id=payload.organization_id,
            request_id=payload.request_id,
            billing_policy_version=payload.billing_policy_version,
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
