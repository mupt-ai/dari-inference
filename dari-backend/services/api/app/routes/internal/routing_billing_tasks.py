"""OIDC-authenticated Cloud Tasks billing handlers."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application.cloud_tasks import (
    CloudTasksAuthenticationError,
    CloudTasksRequestError,
    CloudTasksTransientError,
)
from agent_host.application.routing_billing_tasks import RoutingBillingTaskCoordinator
from agent_host.contracts import RoutingBillingFinalizationPayload
from agent_host.db import BillingRecordConflictError
from agent_host.observability import capture_exception
from app.dependencies import (
    get_app_settings,
    get_billing_task_oidc_verifier,
    get_db_session,
    get_routing_billing_task_coordinator,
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
    coordinator: RoutingBillingTaskCoordinator = Depends(
        get_routing_billing_task_coordinator
    ),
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
        await coordinator.finalize(session, payload)
    except (
        BillingRecordConflictError,
        ValueError,
    ) as exc:
        capture_exception(
            exc,
            operation="billing.task_finalization_rejected",
            context={
                "request_id": payload.request_id,
                "organization_id": payload.organization_id,
            },
        )
        # Retrying deterministic facts cannot repair them. The full routing
        # report remains available to reconciliation when no event exists.
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    except CloudTasksTransientError as exc:
        # The canonical event already committed. Retry this finalization task
        # so the same idempotent call can complete the delivery handoff.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Billing delivery task handoff is temporarily unavailable.",
        ) from exc
    except (CloudTasksAuthenticationError, CloudTasksRequestError) as exc:
        # Authentication or deterministic request rejection cannot improve on
        # task retry. Report one sanitized error and let reconciliation repair
        # the still-pending canonical event after configuration is corrected.
        kind = (
            "authentication"
            if isinstance(exc, CloudTasksAuthenticationError)
            else "request"
        )
        capture_exception(
            RuntimeError(f"Cloud Tasks {kind} failure during billing handoff."),
            operation="billing.task_delivery_handoff_rejected",
            context={
                "request_id": payload.request_id,
                "organization_id": payload.organization_id,
                "error_kind": kind,
            },
        )
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
