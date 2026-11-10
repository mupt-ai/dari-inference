"""Ingest charges Dari's flat per-decision router fee from the routing report."""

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

RECEIVED_AT = datetime(2026, 9, 8, 12, tzinfo=UTC)
COMPLETED_AT = RECEIVED_AT + timedelta(seconds=4)


def _report(env: LogEnv, *, key_source: str = "user", **overrides: object):
    values: dict[str, object] = {
        "billing_terminal_outcome": "completed",
        "received_at": RECEIVED_AT,
        "completed_at": COMPLETED_AT,
    }
    values.update(overrides)
    report = env_payload(env, **values)
    if report.billing_provider_attempts:
        report = report.model_copy(
            update={
                "billing_provider_attempts": [
                    attempt.model_copy(update={"provider_key_source": key_source})
                    for attempt in report.billing_provider_attempts
                ]
            }
        )
    return report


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
async def test_a_routing_decision_pays_one_cent_once(log_env: LogEnv) -> None:
    report = _report(log_env, request_id="fee-decision")

    stored = await log_env.service.record_request(log_env.session, report)
    replay = await log_env.service.record_request(log_env.session, report)

    assert stored.created is True and replay.created is False
    rows = await _fee_rows(log_env)
    assert len(rows) == 1
    fee = rows[0]
    assert fee.organization_id == log_env.organization_id
    assert fee.managed is True
    assert fee.provider == "dari"
    assert fee.provider_request_id == "fee-decision"
    assert fee.model == "anthropic/claude-fable-5"
    assert Decimal(fee.total_cost_usd) == Decimal("0.01")
    assert fee.metadata_json is not None
    assert fee.metadata_json["router_id"] == log_env.router_id
    assert fee.metadata_json["selector_model"] == "openai/gpt-5.4-nano"


@pytest.mark.asyncio
@pytest.mark.parametrize("key_source", ["user", "managed"])
async def test_the_fee_ignores_cost_and_savings(
    log_env: LogEnv, key_source: str
) -> None:
    # A benchmark cheaper than the served model saved nothing; the decision
    # still costs the same flat fee on either paid key source.
    report = _report(
        log_env,
        key_source=key_source,
        request_id=f"fee-{key_source}",
        benchmark_replay_cost_usd=Decimal("0.0001"),
    )

    await log_env.service.record_request(log_env.session, report)

    assert [Decimal(row.total_cost_usd) for row in await _fee_rows(log_env)] == [
        Decimal("0.01")
    ]


@pytest.mark.asyncio
async def test_a_canceled_request_still_pays_for_its_decision(
    log_env: LogEnv,
) -> None:
    report = _report(
        log_env,
        request_id="fee-canceled",
        billing_terminal_outcome="customer_canceled",
    )

    await log_env.service.record_request(log_env.session, report)

    assert [Decimal(row.total_cost_usd) for row in await _fee_rows(log_env)] == [
        Decimal("0.01")
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("key_source", "overrides", "update"),
    [
        # A held lease or pin reuses an earlier decision: no selector ran.
        ("user", {}, {"selector": None}),
        # Only one model/thinking-level pair fit, so the policy chose nothing.
        (
            "user",
            {},
            {"decision_details": {"selector_policy_bypass": "single_candidate"}},
        ),
        # Personal subscriptions owe no credits.
        ("subscription", {}, {}),
        # A failed request carries no billable work.
        ("user", {"billing_terminal_outcome": "provider_failed"}, {}),
        # Reports without billing facts carry nothing to price.
        (
            "user",
            {"billing_terminal_outcome": None, "billing_provider_attempts": None},
            {},
        ),
    ],
)
async def test_no_fee_row_without_a_billable_decision(
    log_env: LogEnv,
    key_source: str,
    overrides: dict[str, object],
    update: dict[str, object],
) -> None:
    report = _report(
        log_env, key_source=key_source, request_id="fee-none", **overrides
    ).model_copy(update=update)

    await log_env.service.record_request(log_env.session, report)

    assert await _fee_rows(log_env) == []
