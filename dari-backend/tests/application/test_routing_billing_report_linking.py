from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from agent_host.application import RoutingBillingService
from agent_host.contracts import (
    RoutingBillingFinalizationPayload,
    RoutingRequestIngestPayload,
)
from agent_host.db import (
    BillingRecordConflictError,
    OrganizationBillingState,
    RoutingBillingEvent,
)

from routing_logs_test_support import (
    LogEnv,
    env_payload,
    log_env as log_env,
)


def _terminal_payload(
    report: RoutingRequestIngestPayload,
    *,
    finalized_at=None,
) -> RoutingBillingFinalizationPayload:
    return RoutingBillingFinalizationPayload(
        request_id=report.request_id,
        organization_id=report.organization_id,
        billing_policy_version=report.billing_policy_version,
        event_schema_version=1,
        provider_attempts=report.billing_provider_attempts,
        benchmark_replay_cost_usd=str(report.benchmark_replay_cost_usd),
        benchmark_pricing_known=True,
        terminal_outcome=report.billing_terminal_outcome,
        admitted_at=report.admitted_at,
        finalized_at=finalized_at or report.completed_at,
    )


@pytest.mark.asyncio
async def test_full_report_links_the_same_event_in_both_arrival_orders(
    log_env: LogEnv,
) -> None:
    session = log_env.session
    session.add(
        OrganizationBillingState(
            organization_id=log_env.organization_id,
            projected_spendable_balance_usd=Decimal("20"),
            billing_policy_version="savings_v1",
            activated_at=datetime(2000, 1, 1, tzinfo=UTC),
        )
    )
    await session.commit()
    admitted_at = datetime.now(tz=UTC)
    completed_at = admitted_at + timedelta(seconds=5)
    billing = RoutingBillingService(deployment_policy="savings_v1")

    event_first_report = env_payload(
        log_env,
        request_id="event-first-report",
        billing_policy_version="savings_v1",
        admitted_at=admitted_at,
        completed_at=completed_at,
    )
    event_first = await billing.finalize(
        session,
        _terminal_payload(event_first_report),
    )
    assert event_first.event is not None
    assert event_first.event.routing_request_id is None

    stored_event_first = await log_env.service.record_request(
        session,
        event_first_report,
    )
    await session.refresh(event_first.event)
    assert event_first.event.routing_request_id == stored_event_first.id

    report_first_report = env_payload(
        log_env,
        request_id="report-first-event",
        prefix_hash="c" * 64,
        billing_policy_version="savings_v1",
        admitted_at=admitted_at,
        completed_at=completed_at,
    )
    stored_report_first = await log_env.service.record_request(
        session,
        report_first_report,
    )
    report_first = await billing.finalize(
        session,
        _terminal_payload(report_first_report),
    )
    assert report_first.event is not None
    assert report_first.event.routing_request_id == stored_report_first.id

    duplicate = await log_env.service.record_request(session, report_first_report)
    assert duplicate.created is False
    assert duplicate.id == stored_report_first.id

    persisted = await session.get(RoutingBillingEvent, report_first.event.id)
    assert persisted is not None
    persisted_finalized_at = persisted.finalized_at
    if persisted_finalized_at.tzinfo is None:
        persisted_finalized_at = persisted_finalized_at.replace(tzinfo=UTC)
    assert persisted_finalized_at == report_first_report.completed_at


@pytest.mark.asyncio
async def test_report_first_rejects_a_different_finalization_timestamp(
    log_env: LogEnv,
) -> None:
    session = log_env.session
    session.add(
        OrganizationBillingState(
            organization_id=log_env.organization_id,
            projected_spendable_balance_usd=Decimal("20"),
            billing_policy_version="savings_v1",
            activated_at=datetime(2000, 1, 1, tzinfo=UTC),
        )
    )
    await session.commit()
    admitted_at = datetime.now(tz=UTC)
    completed_at = admitted_at + timedelta(seconds=5)
    report = env_payload(
        log_env,
        request_id="timestamp-conflict",
        billing_policy_version="savings_v1",
        admitted_at=admitted_at,
        completed_at=completed_at,
    )
    await log_env.service.record_request(session, report)

    billing = RoutingBillingService(deployment_policy="savings_v1")
    with pytest.raises(BillingRecordConflictError, match="finalization timestamps"):
        await billing.finalize(
            session,
            _terminal_payload(
                report,
                finalized_at=completed_at + timedelta(milliseconds=1),
            ),
        )


@pytest.mark.asyncio
async def test_report_lands_unlinked_when_the_ledger_disagrees_with_it(
    log_env: LogEnv,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[tuple[str, dict[str, object]]] = []

    def record(exc, *, operation, context=None):
        captured.append((operation, dict(context or {})))
        return None

    monkeypatch.setattr(
        "agent_host.application.routing_logs.capture_exception", record
    )
    session = log_env.session
    session.add(
        OrganizationBillingState(
            organization_id=log_env.organization_id,
            projected_spendable_balance_usd=Decimal("20"),
            billing_policy_version="savings_v1",
            activated_at=datetime(2000, 1, 1, tzinfo=UTC),
        )
    )
    await session.commit()
    admitted_at = datetime.now(tz=UTC)
    completed_at = admitted_at + timedelta(seconds=5)
    billing = RoutingBillingService(deployment_policy="savings_v1")
    report = env_payload(
        log_env,
        request_id="ledger-disagrees",
        billing_policy_version="savings_v1",
        admitted_at=admitted_at,
        completed_at=completed_at,
    )
    finalized = await billing.finalize(
        session,
        _terminal_payload(report, finalized_at=completed_at + timedelta(seconds=1)),
    )
    assert finalized.event is not None

    stored = await log_env.service.record_request(session, report)

    assert stored.created is True
    await session.refresh(finalized.event)
    assert finalized.event.routing_request_id is None
    assert captured == [
        (
            "billing.report_link_conflict",
            {
                "request_id": "ledger-disagrees",
                "organization_id": log_env.organization_id,
                "routing_request_id": stored.id,
            },
        )
    ]
