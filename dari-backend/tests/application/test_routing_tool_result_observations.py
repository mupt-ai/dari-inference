from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from agent_host.contracts import (
    RoutingRequestIngestPayload,
    RoutingToolResultObservationIngest,
    RoutingToolSkillEventIngest,
)
from agent_host.db import (
    RoutingRequest,
    RoutingToolResultObservation,
    RoutingToolSkillEvent,
)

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
    session: AsyncSession,
) -> list[tuple[str, str, str]]:
    call_request = aliased(RoutingRequest)
    result_request = aliased(RoutingRequest)
    ranked_matches = (
        select(
            call_request.id.label("call_request_id"),
            result_request.id.label("result_request_id"),
            RoutingToolResultObservation.tool_call_id.label("tool_call_id"),
            result_request.received_at.label("result_received_at"),
            RoutingToolResultObservation.ordinal.label("result_ordinal"),
            func.row_number()
            .over(
                partition_by=RoutingToolResultObservation.id,
                order_by=(
                    call_request.completed_at.desc(),
                    call_request.id.desc(),
                    RoutingToolSkillEvent.id.desc(),
                ),
            )
            .label("match_rank"),
        )
        .select_from(RoutingToolResultObservation)
        .join(
            result_request,
            result_request.id == RoutingToolResultObservation.routing_request_id,
        )
        .join(
            RoutingToolSkillEvent,
            and_(
                RoutingToolResultObservation.exchange_context_hash
                == RoutingToolSkillEvent.exchange_context_hash,
                RoutingToolResultObservation.tool_call_id
                == RoutingToolSkillEvent.tool_call_id,
            ),
        )
        .join(
            call_request,
            call_request.id == RoutingToolSkillEvent.routing_request_id,
        )
        .where(
            RoutingToolSkillEvent.event_type == "tool_call",
            RoutingToolSkillEvent.exchange_context_hash.is_not(None),
            RoutingToolSkillEvent.tool_call_id.is_not(None),
            call_request.organization_id == result_request.organization_id,
            call_request.router_id == result_request.router_id,
            call_request.api_key_id.is_not_distinct_from(result_request.api_key_id),
            call_request.source_protocol == result_request.source_protocol,
            call_request.completed_at.is_not(None),
            call_request.completed_at <= result_request.received_at,
        )
        .subquery()
    )
    statement = (
        select(
            ranked_matches.c.call_request_id,
            ranked_matches.c.result_request_id,
            ranked_matches.c.tool_call_id,
        )
        .where(ranked_matches.c.match_rank == 1)
        .order_by(
            ranked_matches.c.result_received_at,
            ranked_matches.c.result_ordinal,
        )
    )
    rows = (await session.execute(statement)).all()
    return [
        (call_request_id, result_request_id, tool_call_id)
        for call_request_id, result_request_id, tool_call_id in rows
        if tool_call_id is not None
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

    assert await _correlated_tool_exchanges(log_env.session) == [
        (call.id, result.id, call_id)
    ]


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
    assert await _correlated_tool_exchanges(log_env.session) == [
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

    assert await _correlated_tool_exchanges(log_env.session) == []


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

    assert await _correlated_tool_exchanges(log_env.session) == [
        (calls[1].id, result.id, call_id)
    ]
