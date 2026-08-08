from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update

from agent_host.application import (
    RoutingConversationTitleService,
)
from agent_host.contracts import RoutingConversationTitleClaimPayload
from agent_host.db import (
    ModelRouter,
    RoutingConversationTitleState,
    RoutingRequest,
)

from routing_logs_test_support import (
    LogEnv,
    env_payload,
    log_env as log_env,
)


def _claim_payload(
    env: LogEnv,
    *,
    source_protocol: str = "openai_chat",
    conversation_id: str = "c-123",
    request_id: str = "current-title-request",
    trigger: str = "initial_candidate",
    observed_user_turn_count: int = 1,
    user_turn_key: str | None = None,
    zdr: bool = False,
) -> RoutingConversationTitleClaimPayload:
    return RoutingConversationTitleClaimPayload.model_validate(
        {
            "organization_id": env.organization_id,
            "router_id": env.router_id,
            "api_key_id": env.api_key_id,
            "attributed_user_id": env.user_id,
            "source_protocol": source_protocol,
            "conversation_id": conversation_id,
            "request_id": request_id,
            "zdr": zdr,
            "trigger": trigger,
            "observed_user_turn_count": observed_user_turn_count,
            "user_turn_key": (
                user_turn_key
                if user_turn_key is not None
                else _turn_key(request_id)
                if trigger == "user_turn"
                else None
            ),
        }
    )


def _turn_key(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


async def _record_request(
    env: LogEnv,
    *,
    request_id: str,
    source_protocol: str = "openai_chat",
    conversation_id: str = "c-123",
    request_kind: str = "user_message",
) -> RoutingRequest:
    payload = env_payload(
        env,
        request_id=request_id,
        source_protocol=source_protocol,
    ).model_copy(
        update={
            "conversation_id": conversation_id,
            "prefix_entry": None,
            "request_kind": request_kind,
        }
    )
    result = await env.service.record_request(env.session, payload)
    request = await env.session.get(RoutingRequest, result.id)
    assert request is not None
    return request


async def test_claim_complete_and_deny_duplicate_initial_title(log_env: LogEnv) -> None:
    service = RoutingConversationTitleService()
    payload = _claim_payload(log_env)

    claim = await service.claim(log_env.session, payload)
    duplicate = await service.claim(log_env.session, payload)
    assert claim is not None
    assert claim.generation == "initial"
    assert duplicate is None

    request = await _record_request(log_env, request_id="initial-title")
    updated = await service.complete(
        log_env.session,
        request_id=request.id,
        claim_token=claim.token,
        title="  “Review\nRouting\u202e Cache Logic”  ",
    )
    assert updated is True
    assert request.conversation_title == "“Review Routing Cache Logic”"
    assert await service.claim(log_env.session, payload) is None

    state = (
        await log_env.session.execute(select(RoutingConversationTitleState))
    ).scalar_one()
    assert state.initial_generated_at is not None
    assert state.refreshed_at is None
    assert state.claim_token is None


async def test_legacy_completion_sanitizes_and_never_overwrites(
    log_env: LogEnv,
) -> None:
    service = RoutingConversationTitleService()
    request = await _record_request(log_env, request_id="legacy-title")
    request_id = request.id

    assert await service.complete_legacy(
        log_env.session,
        request_id=request_id,
        title="  “Review\nRouting\u202e Cache Logic”  ",
    )
    assert not await service.complete_legacy(
        log_env.session,
        request_id=request_id,
        title="Replacement Title",
    )
    persisted = await log_env.session.get(RoutingRequest, request_id)
    assert persisted is not None
    assert persisted.conversation_title == "“Review Routing Cache Logic”"
    state = (
        await log_env.session.execute(select(RoutingConversationTitleState))
    ).scalar_one()
    assert state.initial_generated_at is not None


async def test_legacy_completion_does_not_race_an_active_claim(log_env: LogEnv) -> None:
    service = RoutingConversationTitleService()
    claim = await service.claim(log_env.session, _claim_payload(log_env))
    assert claim is not None
    legacy_request = await _record_request(log_env, request_id="legacy-race")
    legacy_request_id = legacy_request.id

    assert not await service.complete_legacy(
        log_env.session,
        request_id=legacy_request_id,
        title="Legacy Runtime Title",
    )
    persisted_legacy = await log_env.session.get(RoutingRequest, legacy_request_id)
    assert persisted_legacy is not None
    assert persisted_legacy.conversation_title is None

    modern_request = await _record_request(log_env, request_id="modern-race")
    assert await service.complete(
        log_env.session,
        request_id=modern_request.id,
        claim_token=claim.token,
        title="Modern Runtime Title",
    )


async def test_legacy_tenth_turn_supersedes_a_slow_initial_claim(
    log_env: LogEnv,
) -> None:
    service = RoutingConversationTitleService()
    claim = await service.claim(
        log_env.session,
        _claim_payload(
            log_env,
            request_id="mixed-rollout-turn-1",
            trigger="user_turn",
            observed_user_turn_count=1,
        ),
    )
    assert claim is not None

    first = await _record_request(log_env, request_id="mixed-rollout-turn-1")
    for turn in range(2, 11):
        latest = await _record_request(
            log_env,
            request_id=f"mixed-rollout-turn-{turn}",
        )

    assert await service.complete_legacy(
        log_env.session,
        request_id=latest.id,
        title="Tenth Turn Legacy Refresh",
    )
    state = (
        await log_env.session.execute(select(RoutingConversationTitleState))
    ).scalar_one()
    assert state.initial_generated_at is not None
    assert state.refreshed_at == state.initial_generated_at
    assert state.claim_token is None
    assert not await service.complete(
        log_env.session,
        request_id=first.id,
        claim_token=claim.token,
        title="Delayed Initial Title",
    )


async def test_legacy_completion_accepts_only_a_proven_tenth_turn_refresh(
    log_env: LogEnv,
) -> None:
    service = RoutingConversationTitleService()
    first = await _record_request(log_env, request_id="legacy-refresh-turn-1")
    assert await service.complete_legacy(
        log_env.session,
        request_id=first.id,
        title="Initial Legacy Title",
    )

    for turn in range(2, 10):
        request = await _record_request(
            log_env,
            request_id=f"legacy-refresh-turn-{turn}",
        )
    assert not await service.complete_legacy(
        log_env.session,
        request_id=request.id,
        title="Premature Legacy Refresh",
    )

    tenth = await _record_request(log_env, request_id="legacy-refresh-turn-10")
    assert await service.complete_legacy(
        log_env.session,
        request_id=tenth.id,
        title="Tenth Turn Legacy Refresh",
    )
    state = (
        await log_env.session.execute(select(RoutingConversationTitleState))
    ).scalar_one()
    assert state.refreshed_at is not None


async def test_legacy_first_title_at_tenth_turn_also_satisfies_refresh(
    log_env: LogEnv,
) -> None:
    service = RoutingConversationTitleService()
    for turn in range(1, 11):
        request = await _record_request(
            log_env,
            request_id=f"legacy-first-title-turn-{turn}",
        )

    assert await service.complete_legacy(
        log_env.session,
        request_id=request.id,
        title="Tenth Turn Imported Title",
    )
    state = (
        await log_env.session.execute(select(RoutingConversationTitleState))
    ).scalar_one()
    assert state.initial_generated_at is not None
    assert state.refreshed_at == state.initial_generated_at

    assert (
        await service.claim(
            log_env.session,
            _claim_payload(
                log_env,
                request_id="legacy-first-title-turn-11",
                trigger="user_turn",
                observed_user_turn_count=11,
            ),
        )
        is None
    )


async def test_delayed_legacy_title_uses_its_request_turn_position(
    log_env: LogEnv,
) -> None:
    service = RoutingConversationTitleService()
    delayed_first = await _record_request(
        log_env,
        request_id="delayed-legacy-turn-1",
    )
    delayed_first_id = delayed_first.id
    second = await _record_request(log_env, request_id="delayed-legacy-turn-2")
    assert await service.complete_legacy(
        log_env.session,
        request_id=second.id,
        title="Initial Legacy Title",
    )
    for turn in range(3, 11):
        latest = await _record_request(
            log_env,
            request_id=f"delayed-legacy-turn-{turn}",
        )
    latest_id = latest.id

    assert not await service.complete_legacy(
        log_env.session,
        request_id=delayed_first_id,
        title="Delayed Turn One Title",
    )
    assert await service.complete_legacy(
        log_env.session,
        request_id=latest_id,
        title="True Tenth Turn Refresh",
    )


async def test_tenth_turn_refresh_is_granted_once(log_env: LogEnv) -> None:
    service = RoutingConversationTitleService()
    initial = await service.claim(log_env.session, _claim_payload(log_env))
    assert initial is not None
    first = await _record_request(log_env, request_id="title-turn-1")
    assert await service.complete(
        log_env.session,
        request_id=first.id,
        claim_token=initial.token,
        title="Initial Conversation Title",
    )

    assert await service.claim(log_env.session, _claim_payload(log_env)) is None
    refresh_payload = _claim_payload(
        log_env,
        request_id="title-turn-10",
        trigger="user_turn",
        observed_user_turn_count=10,
    )
    refresh = await service.claim(log_env.session, refresh_payload)
    assert refresh is not None
    assert refresh.generation == "refresh"
    assert await service.release(log_env.session, refresh.token) is True
    retry_payload = _claim_payload(
        log_env,
        request_id="title-turn-11",
        trigger="user_turn",
        observed_user_turn_count=11,
    )
    refresh = await service.claim(log_env.session, retry_payload)
    assert refresh is not None
    assert refresh.generation == "refresh"
    refresh_request = await _record_request(log_env, request_id="title-turn-11")
    assert await service.complete(
        log_env.session,
        request_id=refresh_request.id,
        claim_token=refresh.token,
        title="Focused Tenth Turn Title",
    )
    assert await service.claim(log_env.session, retry_payload) is None


async def test_tenth_turn_supersedes_a_slow_initial_claim(
    log_env: LogEnv,
) -> None:
    service = RoutingConversationTitleService()
    first_payload = _claim_payload(
        log_env,
        request_id="slow-title-turn-1",
        trigger="user_turn",
        observed_user_turn_count=1,
    )
    initial = await service.claim(log_env.session, first_payload)
    assert initial is not None

    for turn in range(2, 10):
        assert (
            await service.claim(
                log_env.session,
                _claim_payload(
                    log_env,
                    request_id=f"slow-title-turn-{turn}",
                    trigger="user_turn",
                    observed_user_turn_count=turn,
                ),
            )
            is None
        )

    tenth = await service.claim(
        log_env.session,
        _claim_payload(
            log_env,
            request_id="slow-title-turn-10",
            trigger="user_turn",
            observed_user_turn_count=10,
        ),
    )
    assert tenth is not None
    assert tenth.generation == "initial"
    assert tenth.token != initial.token

    state = (
        await log_env.session.execute(select(RoutingConversationTitleState))
    ).scalar_one()
    assert state.max_observed_user_turn_count == 10
    assert state.claim_observed_user_turn_count == 10

    first_request = await _record_request(log_env, request_id="slow-title-turn-1")
    assert not await service.complete(
        log_env.session,
        request_id=first_request.id,
        claim_token=initial.token,
        title="Initial Slow Title",
    )
    tenth_request = await _record_request(log_env, request_id="slow-title-turn-10")
    assert await service.complete(
        log_env.session,
        request_id=tenth_request.id,
        claim_token=tenth.token,
        title="Focused Tenth Turn Title",
    )
    await log_env.session.refresh(state)
    assert state.initial_generated_at is not None
    assert state.refreshed_at == state.initial_generated_at
    assert (
        await service.claim(
            log_env.session,
            _claim_payload(
                log_env,
                request_id="slow-title-turn-11",
                trigger="user_turn",
                observed_user_turn_count=11,
            ),
        )
        is None
    )


async def test_refresh_is_not_lost_when_persisted_turns_jump_past_ten(
    log_env: LogEnv,
) -> None:
    service = RoutingConversationTitleService()
    initial = await service.claim(log_env.session, _claim_payload(log_env))
    assert initial is not None
    first = await _record_request(log_env, request_id="jump-turn-1")
    assert await service.complete(
        log_env.session,
        request_id=first.id,
        claim_token=initial.token,
        title="Initial Conversation Title",
    )

    for turn in range(2, 12):
        await _record_request(log_env, request_id=f"jump-turn-{turn}")

    refresh = await service.claim(
        log_env.session,
        _claim_payload(
            log_env,
            request_id="jump-turn-11",
            trigger="user_turn",
            observed_user_turn_count=1,
        ),
    )

    assert refresh is not None
    assert refresh.generation == "refresh"


async def test_compacted_tenth_turn_uses_persisted_user_requests_without_race(
    log_env: LogEnv,
) -> None:
    service = RoutingConversationTitleService()
    initial = await service.claim(
        log_env.session,
        _claim_payload(log_env, request_id="compacted-turn-1"),
    )
    assert initial is not None
    first = await _record_request(log_env, request_id="compacted-turn-1")
    assert await service.complete(
        log_env.session,
        request_id=first.id,
        claim_token=initial.token,
        title="Initial Compacted Conversation Title",
    )

    for turn in range(2, 10):
        await _record_request(log_env, request_id=f"compacted-turn-{turn}")
    assert (
        await service.claim(
            log_env.session,
            _claim_payload(
                log_env,
                request_id="compacted-turn-9",
                trigger="user_turn",
                observed_user_turn_count=2,
            ),
        )
        is None
    )
    await _record_request(
        log_env,
        request_id="claude-internal-title-request",
        request_kind="other",
    )
    tenth = await _record_request(log_env, request_id="compacted-turn-10")

    refresh = await service.claim(
        log_env.session,
        _claim_payload(
            log_env,
            request_id=tenth.request_id,
            trigger="user_turn",
            observed_user_turn_count=2,
        ),
    )

    assert refresh is not None
    assert refresh.generation == "refresh"


async def test_imported_tenth_turn_without_a_title_gets_initial_generation(
    log_env: LogEnv,
) -> None:
    service = RoutingConversationTitleService()
    claim = await service.claim(
        log_env.session,
        _claim_payload(
            log_env,
            trigger="user_turn",
            observed_user_turn_count=10,
        ),
    )

    assert claim is not None
    assert claim.generation == "initial"
    request = await _record_request(log_env, request_id="current-title-request")
    assert await service.complete(
        log_env.session,
        request_id=request.id,
        claim_token=claim.token,
        title="Imported Tenth Turn Title",
    )
    assert (
        await service.claim(
            log_env.session,
            _claim_payload(
                log_env,
                request_id="imported-turn-11",
                trigger="user_turn",
                observed_user_turn_count=11,
            ),
        )
        is None
    )
    state = (
        await log_env.session.execute(select(RoutingConversationTitleState))
    ).scalar_one()
    assert state.initial_generated_at is not None
    assert state.refreshed_at == state.initial_generated_at
    assert state.max_observed_user_turn_count == 10
    assert state.seen_user_turn_keys == [_turn_key("current-title-request")]


async def test_imported_history_then_compaction_preserves_tenth_turn_refresh(
    log_env: LogEnv,
) -> None:
    service = RoutingConversationTitleService()
    initial_payload = _claim_payload(
        log_env,
        request_id="imported-turn-9",
        trigger="user_turn",
        observed_user_turn_count=9,
    )
    initial = await service.claim(log_env.session, initial_payload)
    assert initial is not None
    imported = await _record_request(log_env, request_id="imported-turn-9")
    assert await service.complete(
        log_env.session,
        request_id=imported.id,
        claim_token=initial.token,
        title="Imported Conversation Title",
    )

    assert await service.claim(log_env.session, initial_payload) is None
    compacted_tenth = await _record_request(log_env, request_id="imported-turn-10")
    refresh = await service.claim(
        log_env.session,
        _claim_payload(
            log_env,
            request_id=compacted_tenth.request_id,
            trigger="user_turn",
            observed_user_turn_count=2,
        ),
    )

    assert refresh is not None
    assert refresh.generation == "refresh"
    state = (
        await log_env.session.execute(select(RoutingConversationTitleState))
    ).scalar_one()
    assert state.max_observed_user_turn_count == 10
    assert state.seen_user_turn_keys == [
        _turn_key("imported-turn-9"),
        _turn_key("imported-turn-10"),
    ]


async def test_harness_turn_count_ignores_injected_user_messages(
    log_env: LogEnv,
) -> None:
    service = RoutingConversationTitleService()
    initial = await service.claim(
        log_env.session,
        _claim_payload(
            log_env,
            source_protocol="openai_responses",
            request_id="codex-turn-1",
            trigger="user_turn",
            observed_user_turn_count=1,
            user_turn_key=_turn_key("turn_1"),
        ),
    )
    assert initial is not None
    first = await _record_request(
        log_env,
        request_id="codex-turn-1",
        source_protocol="openai_responses",
    )
    assert await service.complete(
        log_env.session,
        request_id=first.id,
        claim_token=initial.token,
        title="Initial Codex Title",
    )

    second = await service.claim(
        log_env.session,
        _claim_payload(
            log_env,
            source_protocol="openai_responses",
            request_id="codex-turn-2",
            trigger="user_turn",
            observed_user_turn_count=2,
            user_turn_key=_turn_key("turn_2"),
        ),
    )

    assert second is None
    state = (
        await log_env.session.execute(select(RoutingConversationTitleState))
    ).scalar_one()
    assert state.max_observed_user_turn_count == 2


async def test_codex_tenth_turn_survives_compaction_and_ignores_retries(
    log_env: LogEnv,
) -> None:
    service = RoutingConversationTitleService()
    turn_nine = _claim_payload(
        log_env,
        source_protocol="openai_responses",
        request_id="codex-turn-9-attempt-1",
        trigger="user_turn",
        observed_user_turn_count=9,
        user_turn_key=_turn_key("turn_9"),
    )
    initial = await service.claim(log_env.session, turn_nine)
    assert initial is not None
    request = await _record_request(
        log_env,
        request_id="codex-turn-9-attempt-1",
        source_protocol="openai_responses",
    )
    assert await service.complete(
        log_env.session,
        request_id=request.id,
        claim_token=initial.token,
        title="Initial Codex Conversation Title",
    )

    retry = turn_nine.model_copy(update={"request_id": "codex-turn-9-attempt-2"})
    assert await service.claim(log_env.session, retry) is None
    state = (
        await log_env.session.execute(select(RoutingConversationTitleState))
    ).scalar_one()
    assert state.max_observed_user_turn_count == 9

    refresh = await service.claim(
        log_env.session,
        _claim_payload(
            log_env,
            source_protocol="openai_responses",
            request_id="codex-turn-10",
            trigger="user_turn",
            observed_user_turn_count=2,
            user_turn_key=_turn_key("turn_10"),
        ),
    )
    assert refresh is not None
    assert refresh.generation == "refresh"
    state = (
        await log_env.session.execute(select(RoutingConversationTitleState))
    ).scalar_one()
    assert state.max_observed_user_turn_count == 10
    assert state.seen_user_turn_keys == [
        _turn_key("turn_9"),
        _turn_key("turn_10"),
    ]


async def test_delayed_codex_retry_does_not_advance_the_turn_count(
    log_env: LogEnv,
) -> None:
    service = RoutingConversationTitleService()
    turn_eight = _claim_payload(
        log_env,
        source_protocol="openai_responses",
        request_id="codex-turn-8",
        trigger="user_turn",
        observed_user_turn_count=8,
        user_turn_key=_turn_key("turn_8"),
    )
    initial = await service.claim(log_env.session, turn_eight)
    assert initial is not None
    request = await _record_request(
        log_env,
        request_id="codex-turn-8",
        source_protocol="openai_responses",
    )
    assert await service.complete(
        log_env.session,
        request_id=request.id,
        claim_token=initial.token,
        title="Initial Codex Title",
    )

    assert (
        await service.claim(
            log_env.session,
            _claim_payload(
                log_env,
                source_protocol="openai_responses",
                request_id="codex-turn-9",
                trigger="user_turn",
                observed_user_turn_count=9,
                user_turn_key=_turn_key("turn_9"),
            ),
        )
        is None
    )
    delayed_retry = turn_eight.model_copy(
        update={"request_id": "codex-turn-8-delayed-retry"}
    )
    assert await service.claim(log_env.session, delayed_retry) is None

    state = (
        await log_env.session.execute(select(RoutingConversationTitleState))
    ).scalar_one()
    assert state.max_observed_user_turn_count == 9
    assert state.seen_user_turn_keys == [
        _turn_key("turn_8"),
        _turn_key("turn_9"),
    ]


async def test_persisted_retry_row_does_not_advance_a_later_modern_turn(
    log_env: LogEnv,
) -> None:
    service = RoutingConversationTitleService()
    first_payload = _claim_payload(
        log_env,
        request_id="turn-1-attempt-1",
        trigger="user_turn",
        observed_user_turn_count=1,
        user_turn_key=_turn_key("turn_1"),
    )
    first_claim = await service.claim(log_env.session, first_payload)
    assert first_claim is not None
    first_request = await _record_request(
        log_env,
        request_id="turn-1-attempt-1",
    )
    assert await service.complete(
        log_env.session,
        request_id=first_request.id,
        claim_token=first_claim.token,
        title="Initial Title",
    )

    retry_payload = first_payload.model_copy(update={"request_id": "turn-1-attempt-2"})
    assert await service.claim(log_env.session, retry_payload) is None
    await _record_request(log_env, request_id="turn-1-attempt-2")

    assert (
        await service.claim(
            log_env.session,
            _claim_payload(
                log_env,
                request_id="turn-2",
                trigger="user_turn",
                observed_user_turn_count=2,
                user_turn_key=_turn_key("turn_2"),
            ),
        )
        is None
    )
    state = (
        await log_env.session.execute(select(RoutingConversationTitleState))
    ).scalar_one()
    assert state.max_observed_user_turn_count == 2
    assert state.seen_user_turn_keys == [
        _turn_key("turn_1"),
        _turn_key("turn_2"),
    ]


async def test_failed_or_expired_claim_can_be_retried(log_env: LogEnv) -> None:
    service = RoutingConversationTitleService()
    payload = _claim_payload(log_env)
    first = await service.claim(log_env.session, payload)
    assert first is not None
    assert await service.release(log_env.session, first.token) is True
    second = await service.claim(log_env.session, payload)
    assert second is not None
    assert second.token != first.token

    await log_env.session.execute(
        update(RoutingConversationTitleState).values(
            claim_expires_at=datetime.now(tz=UTC) - timedelta(seconds=1)
        )
    )
    await log_env.session.commit()
    third = await service.claim(log_env.session, payload)
    assert third is not None
    assert third.token != second.token


async def test_existing_request_titles_seed_generation_state(log_env: LogEnv) -> None:
    service = RoutingConversationTitleService()
    first = await _record_request(log_env, request_id="legacy-title-1")
    first.conversation_title = "Existing Legacy Title"
    await log_env.session.commit()

    assert await service.claim(log_env.session, _claim_payload(log_env)) is None
    refresh = await service.claim(
        log_env.session,
        _claim_payload(
            log_env,
            trigger="user_turn",
            observed_user_turn_count=10,
        ),
    )
    assert refresh is not None
    assert refresh.generation == "refresh"


async def test_seed_does_not_treat_an_early_second_title_as_the_refresh(
    log_env: LogEnv,
) -> None:
    service = RoutingConversationTitleService()
    first = await _record_request(log_env, request_id="early-seed-title-1")
    first.conversation_title = "First Historical Title"
    second = await _record_request(log_env, request_id="early-seed-title-2")
    second.conversation_title = "Second Early Historical Title"
    await log_env.session.commit()

    assert await service.claim(log_env.session, _claim_payload(log_env)) is None
    state = (
        await log_env.session.execute(select(RoutingConversationTitleState))
    ).scalar_one()
    assert state.initial_generated_at == first.received_at
    assert state.refreshed_at is None


async def test_same_conversation_id_isolated_by_source_protocol(
    log_env: LogEnv,
) -> None:
    service = RoutingConversationTitleService()
    chat = await service.claim(log_env.session, _claim_payload(log_env))
    responses = await service.claim(
        log_env.session,
        _claim_payload(log_env, source_protocol="openai_responses"),
    )
    anthropic = await service.claim(
        log_env.session,
        _claim_payload(log_env, source_protocol="anthropic_messages"),
    )
    assert chat is not None
    assert responses is not None
    assert anthropic is not None
    assert len({chat.token, responses.token, anthropic.token}) == 3


async def test_claim_and_completion_fail_closed_for_zdr(log_env: LogEnv) -> None:
    service = RoutingConversationTitleService()
    assert (
        await service.claim(
            log_env.session,
            _claim_payload(log_env, zdr=True),
        )
        is None
    )
    states = await log_env.session.execute(select(RoutingConversationTitleState))
    assert list(states.scalars()) == []

    claim = await service.claim(log_env.session, _claim_payload(log_env))
    assert claim is not None
    request = await _record_request(log_env, request_id="current-zdr-title")
    legacy_request = await _record_request(log_env, request_id="legacy-zdr-title")
    request_id = request.id
    legacy_request_id = legacy_request.id
    await log_env.session.execute(
        update(ModelRouter).where(ModelRouter.id == log_env.router_id).values(zdr=True)
    )
    await log_env.session.commit()
    assert (
        await service.complete(
            log_env.session,
            request_id=request_id,
            claim_token=claim.token,
            title="Must Not Persist",
        )
        is False
    )
    assert (
        await service.complete_legacy(
            log_env.session,
            request_id=legacy_request_id,
            title="Must Not Persist Either",
        )
        is False
    )
    current = await log_env.session.get(RoutingRequest, request_id)
    legacy = await log_env.session.get(RoutingRequest, legacy_request_id)
    assert current is not None and current.conversation_title is None
    assert legacy is not None and legacy.conversation_title is None


async def test_completion_rejects_a_request_from_another_protocol(
    log_env: LogEnv,
) -> None:
    service = RoutingConversationTitleService()
    claim = await service.claim(log_env.session, _claim_payload(log_env))
    assert claim is not None
    request = await _record_request(
        log_env,
        request_id="wrong-protocol-title",
        source_protocol="openai_responses",
    )
    assert (
        await service.complete(
            log_env.session,
            request_id=request.id,
            claim_token=claim.token,
            title="Must Not Cross Protocols",
        )
        is False
    )
    assert request.conversation_title is None
