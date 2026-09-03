from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import update

from agent_host.application import RoutingConversationTitleService
from agent_host.db import ModelRouter, RoutingRequest

from routing_logs_test_support import LogEnv, env_payload, log_env as log_env

BASE_TIME = datetime(2026, 8, 10, tzinfo=UTC)


async def _record_request(
    env: LogEnv,
    *,
    ordinal: int,
    conversation_id: str = "conversation-title-test",
    agent_session_id: str | None = None,
    source_protocol: str = "openai_chat",
    request_kind: str = "user_message",
    shared: bool = False,
) -> RoutingRequest:
    payload = env_payload(
        env,
        request_id=f"title-request-{conversation_id}-{source_protocol}-{ordinal}",
        source_protocol=source_protocol,
    ).model_copy(
        update={
            "api_key_id": None if shared else env.api_key_id,
            "attributed_user_id": None if shared else env.user_id,
            "conversation_id": conversation_id,
            "agent_session_id": agent_session_id,
            "prefix_entry": None,
            "request_kind": request_kind,
            "received_at": BASE_TIME + timedelta(seconds=ordinal),
        }
    )
    result = await env.service.record_request(env.session, payload)
    request = await env.session.get(RoutingRequest, result.id)
    assert request is not None
    return request


async def _record_turns(
    env: LogEnv,
    count: int,
    *,
    conversation_id: str = "conversation-title-test",
    source_protocol: str = "openai_chat",
) -> list[RoutingRequest]:
    return [
        await _record_request(
            env,
            ordinal=ordinal,
            conversation_id=conversation_id,
            source_protocol=source_protocol,
        )
        for ordinal in range(1, count + 1)
    ]


async def test_stores_one_sanitized_initial_title(log_env: LogEnv) -> None:
    service = RoutingConversationTitleService()
    request = await _record_request(log_env, ordinal=1)

    assert (
        await service.eligible_generation(
            log_env.session,
            request_id=request.id,
            trigger="user_turn",
        )
        == "initial"
    )
    assert await service.record_title(
        log_env.session,
        request_id=request.id,
        title="  “Review\nRouting\u202e Cache Logic”  ",
    )
    await log_env.session.refresh(request)
    assert request.conversation_title == "“Review Routing Cache Logic”"
    assert (
        await service.eligible_generation(
            log_env.session,
            request_id=request.id,
            trigger="user_turn",
        )
        is None
    )
    assert not await service.record_title(
        log_env.session,
        request_id=request.id,
        title="Replacement Title",
    )


async def test_refreshes_once_at_the_tenth_user_request(log_env: LogEnv) -> None:
    service = RoutingConversationTitleService()
    turns = await _record_turns(log_env, 10)
    assert await service.record_title(
        log_env.session,
        request_id=turns[0].id,
        title="Initial Title",
    )

    assert (
        await service.eligible_generation(
            log_env.session,
            request_id=turns[8].id,
            trigger="user_turn",
        )
        is None
    )
    assert (
        await service.eligible_generation(
            log_env.session,
            request_id=turns[9].id,
            trigger="user_turn",
        )
        == "refresh"
    )
    assert await service.record_title(
        log_env.session,
        request_id=turns[9].id,
        title="Representative Tenth Turn Title",
    )

    eleventh = await _record_request(log_env, ordinal=11)
    assert (
        await service.eligible_generation(
            log_env.session,
            request_id=eleventh.id,
            trigger="user_turn",
        )
        is None
    )


async def test_failed_tenth_turn_can_retry_on_the_next_user_request(
    log_env: LogEnv,
) -> None:
    service = RoutingConversationTitleService()
    turns = await _record_turns(log_env, 11)
    assert await service.record_title(
        log_env.session,
        request_id=turns[0].id,
        title="Initial Title",
    )

    for request in turns[9:]:
        assert (
            await service.eligible_generation(
                log_env.session,
                request_id=request.id,
                trigger="user_turn",
            )
            == "refresh"
        )


async def test_initial_title_at_or_after_tenth_turn_needs_no_refresh(
    log_env: LogEnv,
) -> None:
    service = RoutingConversationTitleService()
    turns = await _record_turns(log_env, 10)

    assert await service.record_title(
        log_env.session,
        request_id=turns[9].id,
        title="Late Initial Title",
    )
    eleventh = await _record_request(log_env, ordinal=11)
    assert (
        await service.eligible_generation(
            log_env.session,
            request_id=eleventh.id,
            trigger="user_turn",
        )
        is None
    )


async def test_tool_continuations_do_not_advance_the_refresh_turn(
    log_env: LogEnv,
) -> None:
    service = RoutingConversationTitleService()
    first = await _record_request(log_env, ordinal=1)
    assert await service.record_title(
        log_env.session,
        request_id=first.id,
        title="Initial Title",
    )
    for ordinal in range(2, 12):
        await _record_request(
            log_env,
            ordinal=ordinal,
            request_kind="tool_continuation",
        )
    ninth_user = await _record_request(log_env, ordinal=12)
    for ordinal in range(13, 20):
        ninth_user = await _record_request(log_env, ordinal=ordinal)
    assert (
        await service.eligible_generation(
            log_env.session,
            request_id=ninth_user.id,
            trigger="user_turn",
        )
        is None
    )
    tenth_user = await _record_request(log_env, ordinal=20)
    assert (
        await service.eligible_generation(
            log_env.session,
            request_id=tenth_user.id,
            trigger="user_turn",
        )
        == "refresh"
    )


async def test_initial_candidate_does_not_overwrite_an_existing_title(
    log_env: LogEnv,
) -> None:
    service = RoutingConversationTitleService()
    first = await _record_request(log_env, ordinal=1, request_kind="other")
    assert await service.record_title(
        log_env.session,
        request_id=first.id,
        title="Imported Conversation",
    )
    second = await _record_request(log_env, ordinal=2, request_kind="other")
    assert (
        await service.eligible_generation(
            log_env.session,
            request_id=second.id,
            trigger="initial_candidate",
        )
        is None
    )


async def test_compacted_context_run_reuses_agent_session_title(
    log_env: LogEnv,
) -> None:
    service = RoutingConversationTitleService()
    first = await _record_request(
        log_env,
        ordinal=1,
        conversation_id="run-before-compaction",
        agent_session_id="stable-session",
    )
    compacted = await _record_request(
        log_env,
        ordinal=2,
        conversation_id="run-after-compaction",
        agent_session_id="stable-session",
    )
    assert await service.record_title(
        log_env.session,
        request_id=first.id,
        title="Stable Session Title",
    )

    assert (
        await service.eligible_generation(
            log_env.session,
            request_id=compacted.id,
            trigger="user_turn",
        )
        is None
    )


async def test_protocols_with_matching_conversation_ids_are_isolated(
    log_env: LogEnv,
) -> None:
    service = RoutingConversationTitleService()
    chat = await _record_request(log_env, ordinal=1, source_protocol="openai_chat")
    responses = await _record_request(
        log_env,
        ordinal=2,
        source_protocol="openai_responses",
    )
    anthropic = await _record_request(
        log_env,
        ordinal=3,
        source_protocol="anthropic_messages",
    )
    assert await service.record_title(
        log_env.session,
        request_id=chat.id,
        title="Chat Title",
    )

    for request in (responses, anthropic):
        assert (
            await service.eligible_generation(
                log_env.session,
                request_id=request.id,
                trigger="user_turn",
            )
            == "initial"
        )


async def test_api_key_and_attributed_user_are_part_of_title_scope(
    log_env: LogEnv,
) -> None:
    service = RoutingConversationTitleService()
    assigned = await _record_request(log_env, ordinal=1)
    shared = await _record_request(
        log_env,
        ordinal=2,
        shared=True,
    )
    assert await service.record_title(
        log_env.session,
        request_id=assigned.id,
        title="Assigned Title",
    )
    assert (
        await service.eligible_generation(
            log_env.session,
            request_id=shared.id,
            trigger="user_turn",
        )
        == "initial"
    )


async def test_zdr_and_missing_requests_are_ineligible(log_env: LogEnv) -> None:
    service = RoutingConversationTitleService()
    request = await _record_request(log_env, ordinal=1)
    request_id = request.id
    await log_env.session.execute(
        update(ModelRouter).where(ModelRouter.id == log_env.router_id).values(zdr=True)
    )
    await log_env.session.commit()

    assert (
        await service.eligible_generation(
            log_env.session,
            request_id=request_id,
            trigger="user_turn",
        )
        is None
    )
    assert not await service.record_title(
        log_env.session,
        request_id=request_id,
        title="Must Not Persist",
    )
    assert (
        await service.eligible_generation(
            log_env.session,
            request_id="rreq_missing",
            trigger="user_turn",
        )
        is None
    )
