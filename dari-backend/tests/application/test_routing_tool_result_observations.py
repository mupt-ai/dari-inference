from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from agent_host.application import (
    SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
    RoutingActivityModelsFilters,
    RoutingActivityService,
    RoutingToolExchangeQuery,
)
from agent_host.contracts import (
    RoutingRequestIngestPayload,
    RoutingToolResultObservationIngest,
    RoutingToolSkillEventIngest,
)
from agent_host.db import RoutingToolResultObservation

from routing_logs_test_support import (
    LogEnv,
    env_payload,
    log_env as log_env,
)


def _tool_call(call_id: str, exchange_hash: str) -> RoutingToolSkillEventIngest:
    return RoutingToolSkillEventIngest(
        event_type="tool_call",
        tool_call_id=call_id,
        exchange_context_hash=exchange_hash,
        capability_id="read_file",
        observed_name="read_file",
        evidence_source="model_tool_call",
        ordinal=2,
    )


def _tool_result(
    call_id: str,
    exchange_hash: str,
    *,
    ordinal: int = 3,
) -> RoutingToolResultObservationIngest:
    return RoutingToolResultObservationIngest(
        tool_call_id=call_id,
        exchange_context_hash=exchange_hash,
        ordinal=ordinal,
    )


def _at(
    payload: RoutingRequestIngestPayload,
    received_at: datetime,
) -> RoutingRequestIngestPayload:
    return payload.model_copy(
        update={
            "received_at": received_at,
            "completed_at": received_at + timedelta(seconds=1),
            "prefix_entry": None,
        }
    )


async def _correlated_tool_exchanges(
    log_env: LogEnv,
) -> list[tuple[str, str, str]]:
    now = datetime.now(tz=UTC)
    page = await RoutingActivityService().tool_exchanges(
        log_env.session,
        log_env.organization_id,
        user_id=log_env.user_id,
        filters=RoutingActivityModelsFilters(
            start=now - timedelta(days=1),
            end=now + timedelta(days=1),
            source_protocols=SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
        ),
        query=RoutingToolExchangeQuery(states=("matched",), limit=200),
    )
    exchanges = sorted(page.items, key=lambda item: item.result_observed_at or now)
    assert all(
        exchange.call_request_id is not None
        and exchange.result_request_id is not None
        and exchange.tool_call_id is not None
        for exchange in exchanges
    )
    return [
        (
            str(exchange.call_request_id),
            str(exchange.result_request_id),
            str(exchange.tool_call_id),
        )
        for exchange in exchanges
    ]


async def test_record_request_persists_parallel_result_observations(
    log_env: LogEnv,
) -> None:
    result = await log_env.service.record_request(
        log_env.session,
        env_payload(
            log_env,
            request_kind="tool_continuation",
            source_protocol="openai_chat",
            tool_result_observations=[
                _tool_result("call_read_1", "c" * 64),
                _tool_result("call_write_1", "c" * 64, ordinal=4),
            ],
        ),
    )

    observations = (
        (
            await log_env.session.execute(
                select(RoutingToolResultObservation).order_by(
                    RoutingToolResultObservation.ordinal
                )
            )
        )
        .scalars()
        .all()
    )
    assert [observation.routing_request_id for observation in observations] == [
        result.id,
        result.id,
    ]
    assert [observation.tool_call_id for observation in observations] == [
        "call_read_1",
        "call_write_1",
    ]
    assert {observation.exchange_context_hash for observation in observations} == {
        "c" * 64
    }


async def test_correlation_handles_out_of_order_telemetry_delivery(
    log_env: LogEnv,
) -> None:
    exchange_hash = "d" * 64
    call_id = "call_out_of_order_1"
    emitted_at = datetime.now(tz=UTC) - timedelta(seconds=5)
    returned_at = emitted_at + timedelta(seconds=2)

    # Persist the result first while retaining the true request timestamps.
    result = await log_env.service.record_request(
        log_env.session,
        _at(
            env_payload(
                log_env,
                request_id="result-arrived-first",
                source_protocol="openai_chat",
                request_kind="tool_continuation",
                tool_result_observations=[_tool_result(call_id, exchange_hash)],
            ),
            returned_at,
        ),
    )
    call = await log_env.service.record_request(
        log_env.session,
        _at(
            env_payload(
                log_env,
                request_id="call-arrived-second",
                source_protocol="openai_chat",
                request_kind="user_message",
                tool_skill_events=[_tool_call(call_id, exchange_hash)],
            ),
            emitted_at,
        ),
    )

    assert await _correlated_tool_exchanges(log_env) == [(call.id, result.id, call_id)]


async def test_repeated_and_unknown_results_remain_append_only(
    log_env: LogEnv,
) -> None:
    exchange_hash = "e" * 64
    call_id = "call_repeated_1"
    start = datetime.now(tz=UTC) - timedelta(seconds=10)
    call = await log_env.service.record_request(
        log_env.session,
        _at(
            env_payload(
                log_env,
                request_id="repeated-call",
                source_protocol="openai_responses",
                request_kind="user_message",
                tool_skill_events=[_tool_call(call_id, exchange_hash)],
            ),
            start,
        ),
    )

    result_ids: list[str] = []
    for index, observed_call_id in enumerate(
        (call_id, call_id, "call_unknown_1"), start=1
    ):
        result = await log_env.service.record_request(
            log_env.session,
            _at(
                env_payload(
                    log_env,
                    request_id=f"repeated-result-{index}",
                    source_protocol="openai_responses",
                    request_kind="tool_continuation",
                    tool_result_observations=[
                        _tool_result(observed_call_id, exchange_hash)
                    ],
                ),
                start + timedelta(seconds=index + 1),
            ),
        )
        result_ids.append(result.id)

    observations = (
        (await log_env.session.execute(select(RoutingToolResultObservation)))
        .scalars()
        .all()
    )
    assert len(observations) == 3
    assert await _correlated_tool_exchanges(log_env) == [
        (call.id, result_ids[0], call_id),
        (call.id, result_ids[1], call_id),
    ]


async def test_correlation_requires_matching_source_protocol(log_env: LogEnv) -> None:
    exchange_hash = "f" * 64
    call_id = "call_protocol_scope_1"
    start = datetime.now(tz=UTC) - timedelta(seconds=5)
    await log_env.service.record_request(
        log_env.session,
        _at(
            env_payload(
                log_env,
                request_id="chat-call",
                source_protocol="openai_chat",
                tool_skill_events=[_tool_call(call_id, exchange_hash)],
            ),
            start,
        ),
    )
    await log_env.service.record_request(
        log_env.session,
        _at(
            env_payload(
                log_env,
                request_id="responses-result",
                source_protocol="openai_responses",
                request_kind="tool_continuation",
                tool_result_observations=[_tool_result(call_id, exchange_hash)],
            ),
            start + timedelta(seconds=2),
        ),
    )

    assert await _correlated_tool_exchanges(log_env) == []


async def test_correlation_selects_latest_exact_runtime_call(log_env: LogEnv) -> None:
    exchange_hash = "1" * 64
    call_id = "call_reused_1"
    start = datetime.now(tz=UTC) - timedelta(seconds=10)
    calls = []
    for index in range(2):
        calls.append(
            await log_env.service.record_request(
                log_env.session,
                _at(
                    env_payload(
                        log_env,
                        request_id=f"runtime-call-{index}",
                        api_key_id=None,
                        attributed_user_id=None,
                        source_protocol="openai_chat",
                        tool_skill_events=[_tool_call(call_id, exchange_hash)],
                    ),
                    start + timedelta(seconds=index * 2),
                ),
            )
        )
    result = await log_env.service.record_request(
        log_env.session,
        _at(
            env_payload(
                log_env,
                request_id="runtime-result",
                api_key_id=None,
                attributed_user_id=None,
                source_protocol="openai_chat",
                request_kind="tool_continuation",
                tool_result_observations=[_tool_result(call_id, exchange_hash)],
            ),
            start + timedelta(seconds=5),
        ),
    )

    assert await _correlated_tool_exchanges(log_env) == [
        (calls[1].id, result.id, call_id)
    ]
