"""Dari's router fee: a flat charge for each routing decision."""

from __future__ import annotations

from decimal import Decimal

from agent_host.contracts import RoutingRequestIngestPayload
from agent_host.db import (
    COST_EVENT_KIND_ROUTER_FEE,
    CostEvent,
)
from agent_host.domain import generate_prefixed_id

# One selector decision on a managed router. Turns that keep a leased or
# pinned model make no decision and pay nothing.
ROUTER_DECISION_FEE_USD = Decimal("0.01")


def router_fee_event(report: RoutingRequestIngestPayload) -> CostEvent | None:
    """Dari's fee for one request, as a credit-consuming cost event.

    A request owes the fee when the selector chose its model and the request
    was served on a managed or own provider key. Requests served by a personal
    subscription, failed requests, and turns without a decision write no row.
    """
    if not _is_billable_decision(report):
        return None
    return CostEvent(
        id=generate_prefixed_id("cost"),
        organization_id=report.organization_id,
        event_kind=COST_EVENT_KIND_ROUTER_FEE,
        provider="dari",
        managed=True,
        provider_request_id=report.request_id,
        model=report.selected_model,
        total_cost_usd=ROUTER_DECISION_FEE_USD,
        started_at=report.received_at,
        ended_at=report.completed_at,
        metadata_json={
            "source": "routing_api",
            "router_id": report.router_id,
            "request_id": report.request_id,
            "provider_key_source": report.provider_key_source,
            "selector_model": (
                report.selector.selector_model if report.selector is not None else None
            ),
            "decision_source": (report.decision_details or {}).get("decision_source"),
        },
    )


def _is_billable_decision(report: RoutingRequestIngestPayload) -> bool:
    if report.selector is None:
        return False
    # The policy skips selection when only one model/thinking-level pair fits.
    if (report.decision_details or {}).get("selector_policy_bypass") == "single_candidate":
        return False
    attempts = report.billing_provider_attempts
    outcome = report.billing_terminal_outcome
    if not attempts or outcome not in ("completed", "customer_canceled"):
        return False
    terminal = attempts[-1]
    return terminal.outcome == outcome and terminal.provider_key_source in {
        "managed",
        "user",
    }
