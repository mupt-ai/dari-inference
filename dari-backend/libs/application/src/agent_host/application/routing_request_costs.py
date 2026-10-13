"""Key-scoped, content-free pricing for external evaluation clients."""

from decimal import Decimal

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application.organizations import OrganizationService
from agent_host.contracts.routing_billing_api import (
    RoutingBillingProviderAttemptPayload,
)
from agent_host.db import RoutingRequest
from agent_host.contracts.routing_request_costs_api import (
    RoutingRequestCost,
    RoutingRequestCostsPayload,
    RoutingRequestCostsResponse,
)


def _attempt_has_no_usage(attempt: RoutingBillingProviderAttemptPayload) -> bool:
    """A failed attempt with explicit zero token usage contributes no cost."""
    return (
        attempt.outcome == "provider_failed"
        and not any(
            (
                attempt.provider_input_tokens,
                attempt.provider_cache_read_tokens,
                attempt.provider_cache_write_tokens,
                attempt.provider_output_tokens,
            )
        )
        and attempt.provider_cost_usd is None
    )


def model_cost(record: RoutingRequest) -> str | None:
    """Sum known, non-estimated costs for attempts that consumed tokens."""
    if record.status not in {"completed", "provider_error", "aborted"}:
        return None
    if record.billing_provider_attempts:
        try:
            attempts = [
                RoutingBillingProviderAttemptPayload.model_validate(a)
                for a in record.billing_provider_attempts
            ]
        except ValidationError:
            return None
        billable_attempts = [
            attempt for attempt in attempts if not _attempt_has_no_usage(attempt)
        ]
        if any(
            not attempt.provider_pricing_known
            or attempt.usage_estimated
            or attempt.provider_cost_usd is None
            for attempt in billable_attempts
        ):
            return None
        total = sum(
            (Decimal(attempt.provider_cost_usd) for attempt in billable_attempts),
            Decimal(0),
        )
    elif record.status == "completed" and record.provider_pricing_known is True:
        # Older terminal records predate attempt-level billing facts.
        total = record.provider_total_cost_usd
    else:
        return None
    if total is None or not Decimal(total).is_finite() or total < 0:
        return None
    return format(Decimal(total), "f")


async def request_costs(
    session: AsyncSession,
    organizations: OrganizationService,
    payload: RoutingRequestCostsPayload,
) -> RoutingRequestCostsResponse | None:
    auth = await organizations.authenticate_api_key(
        session,
        plaintext_key=payload.api_key,
        required_key_type=None,
        touch_last_used=False,
    )
    if auth is None:
        return None

    # Fetch only the requested IDs and the small set of pricing fields. In
    # particular, don't load request/response blobs or unrelated conversation rows.
    query = select(
        RoutingRequest.request_id,
        RoutingRequest.status,
        RoutingRequest.billing_provider_attempts,
        RoutingRequest.provider_pricing_known,
        RoutingRequest.provider_total_cost_usd,
        RoutingRequest.selected_model,
        RoutingRequest.provider_key_source,
    ).where(
        RoutingRequest.organization_id == auth.organization_id,
        RoutingRequest.api_key_id == auth.api_key_id,
        RoutingRequest.request_id.in_([str(i) for i in payload.request_ids]),
    )
    matched = (await session.execute(query)).all()
    rows = [
        RoutingRequestCost(
            request_id=row.request_id,
            model_cost_usd=model_cost(row),
            selected_model=row.selected_model,
            provider_key_source=row.provider_key_source,
        )
        for row in matched
    ]
    return RoutingRequestCostsResponse(
        complete=len(rows) == len(payload.request_ids),
        data=rows,
    )
