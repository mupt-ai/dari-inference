from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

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


async def test_repeated_and_unknown_results_remain_append_only(
    log_env: LogEnv,
) -> None:
    exchange_hash = "e" * 64
    call_id = "call_repeated_1"
    start = datetime.now(tz=UTC) - timedelta(seconds=10)
    await log_env.service.record_request(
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

    for index, observed_call_id in enumerate(
        (call_id, call_id, "call_unknown_1"), start=1
    ):
        await log_env.service.record_request(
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

    observations = (
        (await log_env.session.execute(select(RoutingToolResultObservation)))
        .scalars()
        .all()
    )
    assert len(observations) == 3
