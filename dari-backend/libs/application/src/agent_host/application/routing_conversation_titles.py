"""Durable, protocol-safe routing conversation title generation state."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal, TypeGuard

from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import RoutingConversationTitleClaimPayload
from agent_host.contracts.helpers.strings import clip_optional_display_string
from agent_host.db import (
    ModelRouter,
    RoutingConversationTitleState,
    RoutingRequest,
)
from agent_host.domain import generate_prefixed_id

CONVERSATION_TITLE_MAX_CHARS = 80
# Pi's provider timeout is 30 minutes. Keep the lease slightly longer so a
# slow in-flight title cannot overlap a second generation claim.
TITLE_CLAIM_LEASE = timedelta(minutes=35)
TITLE_REFRESH_USER_TURN = 10
MAX_SEEN_USER_TURN_KEYS = 32

ConversationTitleGeneration = Literal["initial", "refresh"]


@dataclass(frozen=True, slots=True)
class RoutingConversationTitleClaim:
    token: str
    generation: ConversationTitleGeneration


@dataclass(frozen=True, slots=True)
class _ConversationTitleScope:
    organization_id: str | None
    router_id: str | None
    api_key_id: str | None
    attributed_user_id: str | None
    source_protocol: str | None
    conversation_id: str | None

    def digest(self) -> str:
        encoded = json.dumps(
            (
                self.organization_id,
                self.router_id,
                self.api_key_id,
                self.attributed_user_id,
                self.source_protocol,
                self.conversation_id,
            ),
            ensure_ascii=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()


class RoutingConversationTitleService:
    """Coordinate title generation without storing prompt-derived claim data."""

    async def claim(
        self,
        session: AsyncSession,
        payload: RoutingConversationTitleClaimPayload,
    ) -> RoutingConversationTitleClaim | None:
        if payload.zdr or not await self._router_allows_titles(session, payload):
            await session.rollback()
            return None

        scope = _payload_scope(payload)
        scope_key = scope.digest()
        await _lock_scope(session, scope_key)
        state = await _get_or_create_state(session, scope)

        await self._seed_existing_generations(session, state)
        now = datetime.now(tz=UTC)
        if state.initial_generated_at is not None and state.refreshed_at is not None:
            if session.is_modified(state, include_collections=False):
                state.updated_at = now
            await session.commit()
            return None
        candidate_turn = await _observe_user_turn(session, state, payload)
        generation: ConversationTitleGeneration | None = None
        if state.claim_token is not None:
            expires_at = _utc(state.claim_expires_at)
            if expires_at is not None and expires_at > now:
                if _supersedes_slow_initial_claim(state, candidate_turn):
                    generation = "initial"
                else:
                    if session.is_modified(state, include_collections=False):
                        state.updated_at = now
                    await session.commit()
                    return None
            else:
                _clear_claim(state)

        if generation is None:
            generation = _next_generation(state, candidate_turn)
        if generation is None:
            if session.is_modified(state, include_collections=False):
                state.updated_at = now
            await session.commit()
            return None

        state.claim_token = generate_prefixed_id("rctc")
        state.claim_kind = generation
        state.claim_expires_at = now + TITLE_CLAIM_LEASE
        state.claim_observed_user_turn_count = state.max_observed_user_turn_count
        state.updated_at = now
        await session.commit()
        return RoutingConversationTitleClaim(
            token=state.claim_token,
            generation=generation,
        )

    async def release(
        self,
        session: AsyncSession,
        claim_token: str,
    ) -> bool:
        state = await _state_for_claim(session, claim_token)
        if state is None:
            await session.rollback()
            return False
        _clear_claim(state)
        state.updated_at = datetime.now(tz=UTC)
        await session.commit()
        return True

    async def complete(
        self,
        session: AsyncSession,
        *,
        request_id: str,
        claim_token: str,
        title: str,
    ) -> bool:
        state = await _state_for_claim(session, claim_token)
        if state is None:
            await session.rollback()
            return False

        normalized = clip_optional_display_string(
            title,
            max_chars=CONVERSATION_TITLE_MAX_CHARS,
        )
        request = await session.get(RoutingRequest, request_id)
        if (
            normalized is None
            or not _has_complete_title_scope(request)
            or not await self._request_allows_title(
                session,
                request,
                expected_scope=_state_scope(state),
            )
        ):
            _clear_claim(state)
            state.updated_at = datetime.now(tz=UTC)
            await session.commit()
            return False

        generation = state.claim_kind
        if generation not in {"initial", "refresh"}:
            _clear_claim(state)
            state.updated_at = datetime.now(tz=UTC)
            await session.commit()
            return False

        return await _commit_completion(
            session,
            state=state,
            request=request,
            title=normalized,
            generation=generation,
            generation_user_turn_count=state.claim_observed_user_turn_count or 0,
        )

    async def complete_legacy(
        self,
        session: AsyncSession,
        *,
        request_id: str,
        title: str,
    ) -> bool:
        """Accept the pre-claim completion shape during a rolling deployment."""
        normalized = clip_optional_display_string(
            title,
            max_chars=CONVERSATION_TITLE_MAX_CHARS,
        )
        request = await session.get(RoutingRequest, request_id)
        if normalized is None or not _has_complete_title_scope(request):
            await session.rollback()
            return False

        scope = _request_scope(request)
        scope_key = scope.digest()
        await _lock_scope(session, scope_key)
        state = await _get_or_create_state(session, scope)
        request = await session.get(
            RoutingRequest,
            request_id,
            populate_existing=True,
            with_for_update=True,
        )
        if not _has_complete_title_scope(
            request
        ) or not await self._request_allows_title(
            session,
            request,
            expected_scope=scope,
        ):
            await session.rollback()
            return False

        await self._seed_existing_generations(session, state)
        now = datetime.now(tz=UTC)
        persisted_user_turns = await _persisted_user_turn_count(session, state)
        title_request_turn = await _request_user_turn_position(session, state, request)
        state.max_observed_user_turn_count = max(
            state.max_observed_user_turn_count,
            persisted_user_turns,
        )
        if state.claim_token is not None:
            expires_at = _utc(state.claim_expires_at)
            if expires_at is not None and expires_at > now:
                if not _supersedes_slow_initial_claim(state, title_request_turn):
                    await session.rollback()
                    return False
            _clear_claim(state)
        generation: ConversationTitleGeneration = "initial"
        if state.initial_generated_at is not None:
            if state.refreshed_at is not None:
                await session.rollback()
                return False
            if title_request_turn < TITLE_REFRESH_USER_TURN:
                await session.rollback()
                return False
            generation = "refresh"

        return await _commit_completion(
            session,
            state=state,
            request=request,
            title=normalized,
            generation=generation,
            generation_user_turn_count=title_request_turn,
        )

    async def _router_allows_titles(
        self,
        session: AsyncSession,
        payload: RoutingConversationTitleClaimPayload,
    ) -> bool:
        result = await session.execute(
            select(ModelRouter.organization_id, ModelRouter.zdr).where(
                ModelRouter.id == payload.router_id
            )
        )
        row = result.one_or_none()
        return bool(
            row and row.organization_id == payload.organization_id and not row.zdr
        )

    async def _request_router_allows_titles(
        self,
        session: AsyncSession,
        request: RoutingRequest,
    ) -> bool:
        if request.router_id is None or request.organization_id is None:
            return False
        result = await session.execute(
            select(ModelRouter.organization_id, ModelRouter.zdr).where(
                ModelRouter.id == request.router_id
            )
        )
        row = result.one_or_none()
        return bool(
            row and row.organization_id == request.organization_id and not row.zdr
        )

    async def _request_allows_title(
        self,
        session: AsyncSession,
        request: RoutingRequest,
        *,
        expected_scope: _ConversationTitleScope | None = None,
    ) -> bool:
        return bool(
            request.conversation_title is None
            and (expected_scope is None or _request_scope(request) == expected_scope)
            and await self._request_router_allows_titles(session, request)
        )

    async def _seed_existing_generations(
        self,
        session: AsyncSession,
        state: RoutingConversationTitleState,
    ) -> None:
        if state.initial_generated_at is not None:
            return
        result = await session.execute(
            select(RoutingRequest)
            .where(
                *_request_group_criteria(state),
                RoutingRequest.conversation_title.is_not(None),
                RoutingRequest.zdr.is_(False),
            )
            .order_by(RoutingRequest.received_at, RoutingRequest.id)
        )
        titled_requests = list(result.scalars())
        if not titled_requests:
            return
        state.initial_generated_at = titled_requests[0].received_at
        for request in titled_requests:
            if (
                await _request_user_turn_position(session, state, request)
                >= TITLE_REFRESH_USER_TURN
            ):
                state.refreshed_at = request.received_at
                break


async def _lock_scope(session: AsyncSession, scope_key: str) -> None:
    if session.get_bind().dialect.name != "postgresql":
        return
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:scope_key, 0))"),
        {"scope_key": scope_key},
    )


async def _get_or_create_state(
    session: AsyncSession,
    scope: _ConversationTitleScope,
) -> RoutingConversationTitleState:
    if (
        scope.organization_id is None
        or scope.router_id is None
        or scope.source_protocol is None
        or scope.conversation_id is None
    ):
        raise ValueError("Conversation title state requires a complete scope.")
    state = await session.get(
        RoutingConversationTitleState,
        scope.digest(),
        with_for_update=True,
    )
    if state is None:
        state = RoutingConversationTitleState(
            scope_key=scope.digest(),
            organization_id=scope.organization_id,
            router_id=scope.router_id,
            api_key_id=scope.api_key_id,
            attributed_user_id=scope.attributed_user_id,
            source_protocol=scope.source_protocol,
            conversation_id=scope.conversation_id,
        )
        session.add(state)
        await session.flush()
        return state
    if _state_scope(state) != scope:
        await session.rollback()
        raise RuntimeError("Conversation title scope digest collision detected.")
    return state


async def _state_for_claim(
    session: AsyncSession,
    claim_token: str,
) -> RoutingConversationTitleState | None:
    result = await session.execute(
        select(RoutingConversationTitleState)
        .where(RoutingConversationTitleState.claim_token == claim_token)
        .with_for_update()
    )
    return result.scalar_one_or_none()


async def _commit_completion(
    session: AsyncSession,
    *,
    state: RoutingConversationTitleState,
    request: RoutingRequest,
    title: str,
    generation: ConversationTitleGeneration,
    generation_user_turn_count: int,
) -> bool:
    now = datetime.now(tz=UTC)
    request.conversation_title = title
    if generation == "initial":
        state.initial_generated_at = now
        if generation_user_turn_count >= TITLE_REFRESH_USER_TURN:
            state.refreshed_at = now
    else:
        state.refreshed_at = now
    _clear_claim(state)
    state.updated_at = now
    await session.commit()
    return True


def _has_complete_title_scope(
    request: RoutingRequest | None,
) -> TypeGuard[RoutingRequest]:
    return bool(
        request is not None
        and not request.zdr
        and request.organization_id is not None
        and request.router_id is not None
        and request.source_protocol is not None
        and request.conversation_id is not None
    )


def _payload_scope(
    payload: RoutingConversationTitleClaimPayload,
) -> _ConversationTitleScope:
    return _ConversationTitleScope(
        organization_id=payload.organization_id,
        router_id=payload.router_id,
        api_key_id=payload.api_key_id,
        attributed_user_id=payload.attributed_user_id,
        source_protocol=payload.source_protocol,
        conversation_id=payload.conversation_id,
    )


def _state_scope(state: RoutingConversationTitleState) -> _ConversationTitleScope:
    return _ConversationTitleScope(
        organization_id=state.organization_id,
        router_id=state.router_id,
        api_key_id=state.api_key_id,
        attributed_user_id=state.attributed_user_id,
        source_protocol=state.source_protocol,
        conversation_id=state.conversation_id,
    )


def _request_scope(request: RoutingRequest) -> _ConversationTitleScope:
    return _ConversationTitleScope(
        organization_id=request.organization_id,
        router_id=request.router_id,
        api_key_id=request.api_key_id,
        attributed_user_id=request.attributed_user_id,
        source_protocol=request.source_protocol,
        conversation_id=request.conversation_id,
    )


def _request_group_criteria(
    state: RoutingConversationTitleState,
) -> tuple[object, ...]:
    return (
        RoutingRequest.organization_id == state.organization_id,
        RoutingRequest.router_id == state.router_id,
        _nullable_equal(RoutingRequest.api_key_id, state.api_key_id),
        _nullable_equal(
            RoutingRequest.attributed_user_id,
            state.attributed_user_id,
        ),
        RoutingRequest.source_protocol == state.source_protocol,
        RoutingRequest.conversation_id == state.conversation_id,
    )


def _nullable_equal(column, value):
    return column.is_(None) if value is None else column == value


async def _observe_user_turn(
    session: AsyncSession,
    state: RoutingConversationTitleState,
    payload: RoutingConversationTitleClaimPayload,
) -> int | None:
    candidate_turn: int | None = None
    if payload.trigger == "user_turn":
        turn_key = payload.user_turn_key
        if turn_key is None:
            raise ValueError("user_turn claims require a semantic turn key")
        seen_keys = state.seen_user_turn_keys
        if turn_key in seen_keys:
            if seen_keys[-1] == turn_key:
                candidate_turn = state.max_observed_user_turn_count
        else:
            turn_evidence = [
                state.max_observed_user_turn_count + 1,
                payload.observed_user_turn_count,
            ]
            if (
                not seen_keys
                and state.max_observed_user_turn_count == 0
                and state.initial_generated_at is not None
            ):
                persisted_prior_turns = await _persisted_user_turn_count(
                    session,
                    state,
                    excluding_request_id=payload.request_id,
                )
                turn_evidence.append(persisted_prior_turns + 1)
            candidate_turn = max(turn_evidence)
            state.seen_user_turn_keys = [
                *seen_keys[-(MAX_SEEN_USER_TURN_KEYS - 1) :],
                turn_key,
            ]
        if candidate_turn is not None:
            state.max_observed_user_turn_count = candidate_turn
    return candidate_turn


def _next_generation(
    state: RoutingConversationTitleState,
    candidate_turn: int | None,
) -> ConversationTitleGeneration | None:
    if state.initial_generated_at is not None and state.refreshed_at is not None:
        return None
    if state.initial_generated_at is None:
        return "initial"
    if candidate_turn is None:
        return None
    if candidate_turn >= TITLE_REFRESH_USER_TURN:
        return "refresh"
    return None


def _supersedes_slow_initial_claim(
    state: RoutingConversationTitleState,
    candidate_turn: int | None,
) -> bool:
    return bool(
        state.claim_kind == "initial"
        and (state.claim_observed_user_turn_count or 0) < TITLE_REFRESH_USER_TURN
        and candidate_turn is not None
        and candidate_turn >= TITLE_REFRESH_USER_TURN
    )


async def _persisted_user_turn_count(
    session: AsyncSession,
    state: RoutingConversationTitleState,
    *,
    excluding_request_id: str | None = None,
) -> int:
    criteria = [
        *_request_group_criteria(state),
        RoutingRequest.request_kind == "user_message",
    ]
    if excluding_request_id is not None:
        criteria.append(RoutingRequest.request_id != excluding_request_id)
    result = await session.execute(
        select(func.count(RoutingRequest.id)).where(*criteria)
    )
    return int(result.scalar_one())


async def _request_user_turn_position(
    session: AsyncSession,
    state: RoutingConversationTitleState,
    request: RoutingRequest,
) -> int:
    if request.request_kind != "user_message":
        return 0
    result = await session.execute(
        select(func.count(RoutingRequest.id)).where(
            *_request_group_criteria(state),
            RoutingRequest.request_kind == "user_message",
            or_(
                RoutingRequest.received_at < request.received_at,
                and_(
                    RoutingRequest.received_at == request.received_at,
                    RoutingRequest.id <= request.id,
                ),
            ),
        )
    )
    return int(result.scalar_one())


def _clear_claim(state: RoutingConversationTitleState) -> None:
    state.claim_token = None
    state.claim_kind = None
    state.claim_expires_at = None
    state.claim_observed_user_turn_count = None


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
