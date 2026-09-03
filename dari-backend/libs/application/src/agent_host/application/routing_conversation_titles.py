"""Conversation-title eligibility and storage for routed requests."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Literal, TypeGuard

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts.helpers.strings import clip_optional_display_string
from agent_host.db import ModelRouter, RoutingRequest

CONVERSATION_TITLE_MAX_CHARS = 80
TITLE_REFRESH_USER_TURN = 10

ConversationTitleGeneration = Literal["initial", "refresh"]
ConversationTitleTrigger = Literal["initial_candidate", "user_turn"]


@dataclass(frozen=True, slots=True)
class _ConversationTitleScope:
    organization_id: str
    router_id: str
    api_key_id: str | None
    attributed_user_id: str | None
    source_protocol: str
    session_marker: str

    def lock_key(self) -> str:
        return json.dumps(
            (
                self.organization_id,
                self.router_id,
                self.api_key_id,
                self.attributed_user_id,
                self.source_protocol,
                self.session_marker,
            ),
            ensure_ascii=True,
            separators=(",", ":"),
        )


@dataclass(frozen=True, slots=True)
class _ConversationTitleStatus:
    has_title: bool
    has_title_at_or_after_refresh_turn: bool
    request_user_turn: int


class RoutingConversationTitleService:
    """Derive title work from persisted, protocol-scoped request history."""

    async def eligible_generation(
        self,
        session: AsyncSession,
        *,
        request_id: str,
        trigger: ConversationTitleTrigger,
    ) -> ConversationTitleGeneration | None:
        request = await session.get(RoutingRequest, request_id)
        if not _has_complete_title_scope(request):
            return None
        if not await _request_router_allows_titles(session, request):
            return None
        return await _generation_for_request(session, request, trigger=trigger)

    async def record_title(
        self,
        session: AsyncSession,
        *,
        request_id: str,
        title: str,
    ) -> bool:
        normalized = clip_optional_display_string(
            title,
            max_chars=CONVERSATION_TITLE_MAX_CHARS,
        )
        if normalized is None:
            return False
        request = await session.get(RoutingRequest, request_id)
        if not _has_complete_title_scope(request):
            await session.rollback()
            return False

        scope = _request_scope(request)
        await _lock_scope(session, scope.lock_key())
        request = await session.get(
            RoutingRequest,
            request_id,
            populate_existing=True,
            with_for_update=True,
        )
        if (
            not _has_complete_title_scope(request)
            or not await _request_router_allows_titles(session, request)
            or request.conversation_title is not None
        ):
            await session.rollback()
            return False

        trigger: ConversationTitleTrigger = (
            "user_turn"
            if request.request_kind == "user_message"
            else "initial_candidate"
        )
        if await _generation_for_request(session, request, trigger=trigger) is None:
            await session.rollback()
            return False

        request.conversation_title = normalized
        await session.commit()
        return True


async def _generation_for_request(
    session: AsyncSession,
    request: RoutingRequest,
    *,
    trigger: ConversationTitleTrigger,
) -> ConversationTitleGeneration | None:
    status = await _conversation_title_status(session, request)
    if not status.has_title:
        return "initial"
    if (
        trigger == "user_turn"
        and request.request_kind == "user_message"
        and status.request_user_turn >= TITLE_REFRESH_USER_TURN
        and not status.has_title_at_or_after_refresh_turn
    ):
        return "refresh"
    return None


async def _conversation_title_status(
    session: AsyncSession,
    request: RoutingRequest,
) -> _ConversationTitleStatus:
    result = await session.execute(
        select(
            RoutingRequest.id,
            RoutingRequest.request_kind,
            RoutingRequest.conversation_title,
        )
        .where(*_request_group_criteria(request))
        .order_by(RoutingRequest.received_at, RoutingRequest.id)
    )
    user_turn = 0
    request_user_turn = 0
    has_title = False
    has_title_at_or_after_refresh_turn = False
    for row in result:
        if row.request_kind == "user_message":
            user_turn += 1
        if row.id == request.id:
            request_user_turn = user_turn
        if row.conversation_title is not None:
            has_title = True
            if user_turn >= TITLE_REFRESH_USER_TURN:
                has_title_at_or_after_refresh_turn = True
    return _ConversationTitleStatus(
        has_title=has_title,
        has_title_at_or_after_refresh_turn=has_title_at_or_after_refresh_turn,
        request_user_turn=request_user_turn,
    )


async def _lock_scope(session: AsyncSession, scope_key: str) -> None:
    if session.get_bind().dialect.name != "postgresql":
        return
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:scope_key, 0))"),
        {"scope_key": scope_key},
    )


async def _request_router_allows_titles(
    session: AsyncSession,
    request: RoutingRequest,
) -> bool:
    result = await session.execute(
        select(ModelRouter.organization_id, ModelRouter.zdr).where(
            ModelRouter.id == request.router_id
        )
    )
    row = result.one_or_none()
    return bool(row and row.organization_id == request.organization_id and not row.zdr)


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


def _request_scope(request: RoutingRequest) -> _ConversationTitleScope:
    if not _has_complete_title_scope(request):
        raise ValueError("Conversation title request requires a complete scope.")
    return _ConversationTitleScope(
        organization_id=request.organization_id,
        router_id=request.router_id,
        api_key_id=request.api_key_id,
        attributed_user_id=request.attributed_user_id,
        source_protocol=request.source_protocol,
        session_marker=request.agent_session_id or request.conversation_id,
    )


def _request_group_criteria(request: RoutingRequest) -> tuple[object, ...]:
    scope = _request_scope(request)
    return (
        RoutingRequest.organization_id == scope.organization_id,
        RoutingRequest.router_id == scope.router_id,
        _nullable_equal(RoutingRequest.api_key_id, scope.api_key_id),
        _nullable_equal(
            RoutingRequest.attributed_user_id,
            scope.attributed_user_id,
        ),
        RoutingRequest.source_protocol == scope.source_protocol,
        func.coalesce(
            func.nullif(RoutingRequest.agent_session_id, ""),
            func.nullif(RoutingRequest.conversation_id, ""),
        )
        == scope.session_marker,
    )


def _nullable_equal(column, value):
    return column.is_(None) if value is None else column == value
