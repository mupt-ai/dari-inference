"""Legacy billing charges Dari's savings fee from the routing report."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from agent_host.db import COST_EVENT_KIND_ROUTER_FEE, CostEvent
from routing_logs_test_support import (
    LogEnv,
    env_payload,
    log_env as log_env,  # noqa: F401
)
from sqlalchemy import select

ADMITTED_AT = datetime(2026, 9, 8, 12, tzinfo=UTC)
COMPLETED_AT = ADMITTED_AT + timedelta(seconds=4)


def _legacy_report(env: LogEnv, **overrides: object):
    values: dict[str, object] = {
        "billing_policy_version": "legacy",
        "admitted_at": ADMITTED_AT,
        "received_at": ADMITTED_AT,
        "completed_at": COMPLETED_AT,
        # The builder's attempt costs $0.40 on the customer's own key; a $1.40
        # benchmark replay leaves $1.00 of savings and a ten percent fee.
        "benchmark_replay_cost_usd": Decimal("1.40"),
    }
    values.update(overrides)
    return env_payload(env, **values)


async def _fee_rows(env: LogEnv) -> list[CostEvent]:
    return list(
        (
            await env.session.scalars(
                select(CostEvent).where(
                    CostEvent.event_kind == COST_EVENT_KIND_ROUTER_FEE
                )
            )
        ).all()
    )


@pytest.mark.asyncio
async def test_user_key_request_pays_the_savings_fee_once(log_env: LogEnv) -> None:
    report = _legacy_report(log_env, request_id="fee-user-key")

    stored = await log_env.service.record_request(log_env.session, report)
    replay = await log_env.service.record_request(log_env.session, report)

    assert stored.created is True and replay.created is False
    rows = await _fee_rows(log_env)
    assert len(rows) == 1
    fee = rows[0]
    assert fee.organization_id == log_env.organization_id
    assert fee.managed is True
    assert fee.provider == "dari"
    assert fee.provider_request_id == "fee-user-key"
    assert fee.model == "anthropic/claude-fable-5"
    assert Decimal(fee.total_cost_usd) == Decimal("0.10")
    assert fee.metadata_json is not None
    assert fee.metadata_json["provider_key_source"] == "user"
    assert Decimal(fee.metadata_json["positive_savings_usd"]) == Decimal("1")
    assert fee.metadata_json["router_id"] == log_env.router_id


@pytest.mark.asyncio
async def test_managed_key_request_pays_the_fee_on_top_of_provider_cost(
    log_env: LogEnv,
) -> None:
    attempts = env_payload(
        log_env, billing_policy_version="legacy", admitted_at=ADMITTED_AT
    ).billing_provider_attempts
    assert attempts is not None
    managed = [
        attempt.model_copy(update={"provider_key_source": "managed"})
        for attempt in attempts
    ]
    report = _legacy_report(
        log_env, request_id="fee-managed", billing_provider_attempts=managed
    )

    await log_env.service.record_request(log_env.session, report)

    # The provider cost itself keeps arriving through the legacy usage post;
    # the fee is the same ten percent of the same savings.
    rows = await _fee_rows(log_env)
    assert [Decimal(row.total_cost_usd) for row in rows] == [Decimal("0.10")]
    assert rows[0].metadata_json is not None
    assert Decimal(rows[0].metadata_json["provider_cost_usd"]) == Decimal("0.4")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "overrides",
    [
        # Savings admissions are charged by finalization, not here.
        {"billing_policy_version": "savings_v1"},
        # No benchmark pricing means no savings to share.
        {"benchmark_replay_cost_usd": None},
        # The benchmark was cheaper: nothing was saved.
        {"benchmark_replay_cost_usd": Decimal("0.05")},
        # A failed request carries no billable work.
        {"billing_terminal_outcome": "provider_failed"},
        # Reports from before admission stamps carry no facts to price.
        {"billing_policy_version": None, "admitted_at": None},
    ],
)
async def test_no_fee_row_when_there_is_nothing_to_charge(
    log_env: LogEnv, overrides: dict[str, object]
) -> None:
    report = _legacy_report(log_env, request_id="fee-none", **overrides)

    await log_env.service.record_request(log_env.session, report)

    assert await _fee_rows(log_env) == []


@pytest.mark.asyncio
async def test_canceled_request_with_estimated_usage_still_pays_the_fee(
    log_env: LogEnv,
) -> None:
    attempts = env_payload(
        log_env,
        billing_policy_version="legacy",
        admitted_at=ADMITTED_AT,
        billing_terminal_outcome="customer_canceled",
    ).billing_provider_attempts
    assert attempts is not None
    estimated = [
        attempt.model_copy(update={"usage_estimated": True}) for attempt in attempts
    ]
    report = _legacy_report(
        log_env,
        request_id="fee-canceled",
        billing_terminal_outcome="customer_canceled",
        billing_provider_attempts=estimated,
    )

    await log_env.service.record_request(log_env.session, report)

    rows = await _fee_rows(log_env)
    assert len(rows) == 1
    assert Decimal(rows[0].total_cost_usd) == Decimal("0.10")
    assert rows[0].metadata_json is not None
    assert rows[0].metadata_json["usage_estimated"] is True
