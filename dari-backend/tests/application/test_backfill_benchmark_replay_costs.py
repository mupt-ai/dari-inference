"""Tests for the one-time benchmark replay backfill script.

The backfill lives in ``scripts/backfill_benchmark_replay_costs.py`` (not in
the packaged library) because it is a one-time operational tool. Tests load
it via importlib so they can exercise the SQL CTE pipeline and ``run_backfill``
without packaging the script.
"""

from __future__ import annotations

import importlib.util
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select

from agent_host.application.routing_model_catalog import RouterModelCost
from agent_host.db import RoutingRequest

from routing_logs_test_support import log_env as log_env, routing_log_payload

_SCRIPT_PATH = (
    Path(__file__).resolve().parents[2]
    / "scripts"
    / "backfill_benchmark_replay_costs.py"
)
_MODULE_NAME = "backfill_benchmark_replay_costs"
_spec = importlib.util.spec_from_file_location(_MODULE_NAME, _SCRIPT_PATH)
assert _spec is not None and _spec.loader is not None
_backfill = importlib.util.module_from_spec(_spec)
sys.modules[_MODULE_NAME] = _backfill
_spec.loader.exec_module(_backfill)

most_expensive_enabled_model_per_router = (
    _backfill.most_expensive_enabled_model_per_router
)
run_backfill = _backfill.run_backfill


async def test_most_expensive_enabled_model_returns_empty_for_no_ids(log_env):
    result = await most_expensive_enabled_model_per_router(
        log_env.session, router_ids=()
    )
    assert result == {}


async def test_most_expensive_enabled_model_returns_empty_for_nonexistent_router(
    log_env,
):
    result = await most_expensive_enabled_model_per_router(
        log_env.session, router_ids=("nonexistent-router-id",)
    )
    assert result == {}


async def test_most_expensive_enabled_model_resolves_router_benchmark(log_env):
    result = await most_expensive_enabled_model_per_router(
        log_env.session, router_ids=(log_env.router_id,)
    )
    assert result
    benchmark = result.get(log_env.router_id)
    assert benchmark is not None
    assert benchmark.model_id
    assert isinstance(benchmark.cost, RouterModelCost)
    assert benchmark.cost.input > 0


async def test_run_backfill_updates_historical_rows(log_env):
    received_at = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    first = routing_log_payload(
        organization_id=log_env.organization_id,
        router_id=log_env.router_id,
        api_key_id=log_env.api_key_id,
        attributed_user_id=log_env.user_id,
        request_id="backfill-1",
        prefix_hash="1" * 64,
        benchmark_replay_cost_usd=None,
        received_at=received_at,
        completed_at=received_at,
    )
    second = routing_log_payload(
        organization_id=log_env.organization_id,
        router_id=log_env.router_id,
        api_key_id=log_env.api_key_id,
        attributed_user_id=log_env.user_id,
        request_id="backfill-2",
        prefix_hash="2" * 64,
        benchmark_replay_cost_usd=None,
        received_at=received_at + timedelta(minutes=1),
        completed_at=received_at + timedelta(minutes=1),
    )
    await log_env.service.record_request(log_env.session, payload=first)
    await log_env.service.record_request(log_env.session, payload=second)

    result = await run_backfill(log_env.session, apply=True)

    assert result.rows_matched >= 2
    assert result.rows_applied >= 2

    rows = (
        (
            await log_env.session.execute(
                select(RoutingRequest)
                .where(RoutingRequest.request_id.in_(("backfill-1", "backfill-2")))
                .order_by(RoutingRequest.received_at)
            )
        )
        .scalars()
        .all()
    )
    assert all(row.benchmark_replay_cost_usd is not None for row in rows)
    assert all(row.benchmark_replay_raw_cost_usd is not None for row in rows)
    assert all(
        row.benchmark_replay_cost_usd
        == (
            min(row.benchmark_replay_raw_cost_usd, row.provider_total_cost_usd)
            if row.selected_model == row.benchmark_model_id
            else row.benchmark_replay_raw_cost_usd
        )
        for row in rows
    )
    assert all(row.benchmark_model_id is not None for row in rows)
    assert all(row.benchmark_estimator_version == "historical-sql-v1" for row in rows)
    assert all(row.benchmark_input_rate_usd_per_mtok is not None for row in rows)
    assert all(row.benchmark_output_rate_usd_per_mtok is not None for row in rows)


async def test_run_backfill_dry_run_does_not_write(log_env, capsys):
    payload = routing_log_payload(
        organization_id=log_env.organization_id,
        router_id=log_env.router_id,
        api_key_id=log_env.api_key_id,
        attributed_user_id=log_env.user_id,
        request_id="backfill-dry-run",
        prefix_hash="3" * 64,
        benchmark_replay_cost_usd=None,
    )
    await log_env.service.record_request(log_env.session, payload=payload)

    result = await run_backfill(log_env.session, apply=False, progress=True)

    output = capsys.readouterr().out
    assert f"{log_env.router_id}: would backfill 1 rows" in output
    assert "Matched 1 rows across 1 routers" in output
    assert result.rows_matched == 1
    assert result.rows_applied == 0
    row = await log_env.session.scalar(
        select(RoutingRequest).where(RoutingRequest.request_id == "backfill-dry-run")
    )
    assert row is not None
    assert row.benchmark_replay_cost_usd is None


async def test_already_populated_rows_are_not_touched(log_env):
    # r1 was already populated by the runtime, r2 is a historical NULL.
    received_at = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    r1 = routing_log_payload(
        organization_id=log_env.organization_id,
        router_id=log_env.router_id,
        api_key_id=log_env.api_key_id,
        attributed_user_id=log_env.user_id,
        request_id="prefilled-1",
        prefix_hash="4" * 64,
        benchmark_replay_cost_usd=Decimal("0.001"),
        received_at=received_at,
        completed_at=received_at,
    )
    r2 = routing_log_payload(
        organization_id=log_env.organization_id,
        router_id=log_env.router_id,
        api_key_id=log_env.api_key_id,
        attributed_user_id=log_env.user_id,
        request_id="prefilled-2",
        prefix_hash="5" * 64,
        benchmark_replay_cost_usd=None,
        received_at=received_at + timedelta(minutes=1),
        completed_at=received_at + timedelta(minutes=1),
    )
    await log_env.service.record_request(log_env.session, payload=r1)
    await log_env.service.record_request(log_env.session, payload=r2)

    result = await run_backfill(log_env.session, apply=True)

    assert result.rows_matched == 1
    assert result.rows_applied == 1

    r1_row = await log_env.session.scalar(
        select(RoutingRequest).where(RoutingRequest.request_id == "prefilled-1")
    )
    assert r1_row is not None
    assert r1_row.benchmark_replay_cost_usd == Decimal("0.001")
