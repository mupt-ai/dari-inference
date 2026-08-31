from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from routing_activity_test_support import (
    ActivityEnv,
    activity_env as activity_env,
    make_request,
)
from routing_tool_exchange_test_support import (
    make_call as _call,
    make_result as _result,
    persist_exchange_rows as _persist,
    read_tool_exchanges as _read,
)


@pytest.mark.asyncio
async def test_tool_exchanges_classify_parallel_chained_repeated_and_unknown_rows(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 8, 1, tzinfo=UTC)
    exchange_hash = "a" * 64
    requests = [
        make_request(
            activity_env,
            suffix="parallel-calls",
            received_at=start,
            source_protocol="anthropic_messages",
            api_key_id=activity_env.assigned_key_id,
        ),
        make_request(
            activity_env,
            suffix="parallel-results-and-chain",
            received_at=start + timedelta(seconds=3),
            source_protocol="anthropic_messages",
            request_kind="tool_continuation",
            api_key_id=activity_env.assigned_key_id,
        ),
        make_request(
            activity_env,
            suffix="chain-result",
            received_at=start + timedelta(seconds=6),
            source_protocol="anthropic_messages",
            request_kind="tool_continuation",
            api_key_id=activity_env.assigned_key_id,
        ),
        make_request(
            activity_env,
            suffix="repeated-result",
            received_at=start + timedelta(seconds=7),
            source_protocol="anthropic_messages",
            request_kind="tool_continuation",
            api_key_id=activity_env.assigned_key_id,
        ),
    ]
    calls = [
        _call(
            suffix="parallel-a",
            request_suffix="parallel-calls",
            ordinal=0,
            call_id="call_a",
            exchange_hash=exchange_hash,
        ),
        _call(
            suffix="parallel-b",
            request_suffix="parallel-calls",
            ordinal=1,
            call_id="call_b",
            exchange_hash=exchange_hash,
            capability_id="write_file",
        ),
        _call(
            suffix="missing-evidence",
            request_suffix="parallel-calls",
            ordinal=2,
            call_id=None,
            exchange_hash=None,
            capability_id="legacy_tool",
        ),
        _call(
            suffix="missing-hash",
            request_suffix="parallel-calls",
            ordinal=3,
            call_id="call_missing_hash",
            exchange_hash=None,
            capability_id="legacy_named_tool",
        ),
        _call(
            suffix="chain-c",
            request_suffix="parallel-results-and-chain",
            ordinal=0,
            call_id="call_c",
            exchange_hash="b" * 64,
            capability_id="shell",
        ),
    ]
    results = [
        _result(
            suffix="parallel-a",
            request_suffix="parallel-results-and-chain",
            ordinal=0,
            call_id="call_a",
            exchange_hash=exchange_hash,
        ),
        _result(
            suffix="parallel-b",
            request_suffix="parallel-results-and-chain",
            ordinal=1,
            call_id="call_b",
            exchange_hash=exchange_hash,
        ),
        _result(
            suffix="unknown",
            request_suffix="parallel-results-and-chain",
            ordinal=2,
            call_id="call_unknown",
            exchange_hash=exchange_hash,
        ),
        _result(
            suffix="missing-hash",
            request_suffix="parallel-results-and-chain",
            ordinal=3,
            call_id="call_missing_hash",
            exchange_hash=None,
        ),
        _result(
            suffix="chain-c",
            request_suffix="chain-result",
            ordinal=0,
            call_id="call_c",
            exchange_hash="b" * 64,
        ),
        _result(
            suffix="repeated-a",
            request_suffix="repeated-result",
            ordinal=0,
            call_id="call_a",
            exchange_hash=exchange_hash,
        ),
    ]
    await _persist(activity_env, requests=requests, calls=calls, results=results)

    page = await _read(
        activity_env,
        start=start - timedelta(seconds=1),
        end=start + timedelta(minutes=1),
    )

    assert page.total_items == 8
    assert [item.state for item in page.items].count("matched") == 4
    assert [item.tool_call_id for item in page.items if item.state == "matched"].count(
        "call_a"
    ) == 2
    unmatched = [item for item in page.items if item.state == "unmatched_call"]
    assert {(item.tool_call_id, item.observed_name) for item in unmatched} == {
        (None, "legacy_tool"),
        ("call_missing_hash", "legacy_named_tool"),
    }
    orphan = [item for item in page.items if item.state == "orphan_result"]
    assert {item.tool_call_id for item in orphan} == {
        "call_unknown",
        "call_missing_hash",
    }
    call_a_latencies = {
        item.result_turnaround_ms
        for item in page.items
        if item.state == "matched" and item.tool_call_id == "call_a"
    }
    assert call_a_latencies == {2000, 6000}
    chain = next(item for item in page.items if item.tool_call_id == "call_c")
    assert chain.result_turnaround_ms == 2000


@pytest.mark.asyncio
async def test_tool_exchanges_choose_latest_eligible_call_independent_of_arrival_order(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 8, 2, tzinfo=UTC)
    exchange_hash = "c" * 64
    result_request = make_request(
        activity_env,
        suffix="duplicate-result",
        received_at=start + timedelta(seconds=10),
        request_kind="tool_continuation",
        api_key_id=None,
        status="provider_error",
    )
    await _persist(
        activity_env,
        requests=[result_request],
        results=[
            _result(
                suffix="duplicate-result",
                request_suffix="duplicate-result",
                ordinal=0,
                call_id="call_reused",
                exchange_hash=exchange_hash,
            )
        ],
    )
    call_requests = [
        make_request(
            activity_env,
            suffix="duplicate-late",
            received_at=start + timedelta(seconds=12),
            api_key_id=None,
        ),
        make_request(
            activity_env,
            suffix="duplicate-new",
            received_at=start + timedelta(seconds=5),
            api_key_id=None,
        ),
        make_request(
            activity_env,
            suffix="duplicate-new-z",
            received_at=start + timedelta(seconds=5),
            api_key_id=None,
        ),
        make_request(
            activity_env,
            suffix="duplicate-old",
            received_at=start,
            api_key_id=None,
        ),
    ]
    await _persist(
        activity_env,
        requests=call_requests,
        calls=[
            _call(
                suffix=suffix,
                request_suffix=f"duplicate-{suffix}",
                ordinal=0,
                call_id="call_reused",
                exchange_hash=exchange_hash,
            )
            for suffix in ("late", "new", "new-z", "old")
        ],
    )

    page = await _read(
        activity_env,
        start=start - timedelta(seconds=1),
        end=start + timedelta(minutes=1),
    )
    matched = next(item for item in page.items if item.state == "matched")
    assert matched.call_request_id == "rr_duplicate-new-z"
    assert {
        item.call_request_id for item in page.items if item.state == "unmatched_call"
    } == {"rr_duplicate-old", "rr_duplicate-new", "rr_duplicate-late"}
    assert all(item.state != "orphan_result" for item in page.items)


@pytest.mark.asyncio
async def test_tool_exchanges_break_same_request_call_ties_by_event_id(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 8, 2, 1, tzinfo=UTC)
    exchange_hash = "9" * 64
    await _persist(
        activity_env,
        requests=[
            make_request(activity_env, suffix="tie-call", received_at=start),
            make_request(
                activity_env,
                suffix="tie-result",
                received_at=start + timedelta(seconds=3),
                request_kind="tool_continuation",
            ),
        ],
        calls=[
            _call(
                suffix=suffix,
                request_suffix="tie-call",
                ordinal=ordinal,
                call_id="call_tie",
                exchange_hash=exchange_hash,
            )
            for ordinal, suffix in enumerate(("tie-a", "tie-z"))
        ],
        results=[
            _result(
                suffix="tie-result",
                request_suffix="tie-result",
                ordinal=0,
                call_id="call_tie",
                exchange_hash=exchange_hash,
            )
        ],
    )

    page = await _read(
        activity_env,
        start=start - timedelta(seconds=1),
        end=start + timedelta(minutes=1),
    )

    matched = next(item for item in page.items if item.state == "matched")
    unmatched = next(item for item in page.items if item.state == "unmatched_call")
    assert matched.call_event_id == "rtse_tie-z"
    assert unmatched.call_event_id == "rtse_tie-a"
