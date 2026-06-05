"""Authenticated and tracked chat completion orchestration."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import suppress
from dataclasses import dataclass
from time import monotonic

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.pi_executor import ProviderExecutionError
from app.schemas.openai_chat import ChatCompletionRequest
from app.services.chat_completions import (
    BufferedChatCompletionResult,
    ChatCompletionErrorResult,
    ChatCompletionResult,
    ChatCompletionService,
    StreamingChatCompletionResult,
)
from app.services.generations import RoutingGenerationRecorder
from app.services.routing_keys import RoutingApiKeyService, RoutingAuthContext


@dataclass(frozen=True, slots=True)
class TrackedBufferedChatCompletionResult:
    """Non-streaming provider response plus generation metadata."""

    request_id: str
    model: str
    message: dict[str, object]
    generation_id: str | None


@dataclass(frozen=True, slots=True)
class TrackedStreamingChatCompletionResult:
    """Streaming provider response plus generation metadata."""

    request_id: str
    model: str
    events: AsyncIterator[dict[str, object]]
    include_usage: bool
    generation_id: str | None


TrackedChatCompletionResult = (
    ChatCompletionErrorResult
    | TrackedBufferedChatCompletionResult
    | TrackedStreamingChatCompletionResult
)


class TrackedChatCompletionService:
    """Add routing auth and generation recording around chat completions."""

    def __init__(
        self,
        *,
        chat_service: ChatCompletionService,
        key_service: RoutingApiKeyService,
        generation_recorder: RoutingGenerationRecorder,
        session_factory: async_sessionmaker[AsyncSession] | None,
        auth_required: bool,
    ) -> None:
        self._chat_service = chat_service
        self._key_service = key_service
        self._generation_recorder = generation_recorder
        self._session_factory = session_factory
        self._auth_required = auth_required

    async def create(
        self,
        payload: ChatCompletionRequest,
        *,
        request_id: str,
        authorization_header: str | None,
        provider_api_key: str | None,
    ) -> TrackedChatCompletionResult:
        """Create a completion and record generation metadata when authenticated."""
        auth_context = await self._authenticate(authorization_header)
        if isinstance(auth_context, ChatCompletionErrorResult):
            return auth_context

        generation_id = await self._create_generation(
            auth_context,
            request_id=request_id,
            payload=payload,
        )
        started_at = monotonic()
        try:
            result = await self._chat_service.create(
                payload,
                request_id=request_id,
                provider_api_key=provider_api_key,
            )
            return await self._track_result(
                result,
                generation_id=generation_id,
                started_at=started_at,
            )
        except Exception:
            await self._mark_uncaught_error(generation_id, started_at=started_at)
            raise

    async def _authenticate(
        self,
        authorization_header: str | None,
    ) -> RoutingAuthContext | ChatCompletionErrorResult | None:
        if not self._auth_required:
            return None

        token = _bearer_token(authorization_header)
        if token is None:
            return _auth_error_result()

        async with self._required_session_factory()() as session:
            resolved = await self._key_service.authenticate_api_key(
                session,
                plaintext_key=token,
            )
        if resolved is None:
            return _auth_error_result()
        return resolved

    async def _create_generation(
        self,
        auth_context: RoutingAuthContext | None,
        *,
        request_id: str,
        payload: ChatCompletionRequest,
    ) -> str | None:
        if auth_context is None:
            return None
        async with self._required_session_factory()() as session:
            generation = await self._generation_recorder.create_generation(
                session,
                auth_context=auth_context,
                request_id=request_id,
                payload=payload,
            )
        return generation.id

    async def _track_result(
        self,
        result: ChatCompletionResult,
        *,
        generation_id: str | None,
        started_at: float,
    ) -> TrackedChatCompletionResult:
        if isinstance(result, ChatCompletionErrorResult):
            await self._mark_error(
                result,
                generation_id,
                started_at=started_at,
            )
            return result
        if isinstance(result, StreamingChatCompletionResult):
            return await self._streaming_result(
                result,
                generation_id=generation_id,
                started_at=started_at,
            )
        return await self._buffered_result(
            result,
            generation_id=generation_id,
            started_at=started_at,
        )

    async def _mark_error(
        self,
        result: ChatCompletionErrorResult,
        generation_id: str | None,
        *,
        started_at: float,
    ) -> None:
        if generation_id is None:
            return
        async with self._required_session_factory()() as session:
            await self._generation_recorder.mark_error(
                session,
                generation_id=generation_id,
                code=result.code,
                message=result.message,
                selected_model=result.selected_model,
                started_at=result.execution_started_at or started_at,
                routing_selection=result.routing_selection,
            )

    async def _mark_uncaught_error(
        self,
        generation_id: str | None,
        *,
        started_at: float,
    ) -> None:
        if generation_id is None:
            return
        with suppress(Exception):
            async with self._required_session_factory()() as session:
                await self._generation_recorder.mark_error(
                    session,
                    generation_id=generation_id,
                    code="internal_error",
                    message="Routing request failed.",
                    started_at=started_at,
                )

    async def _buffered_result(
        self,
        result: BufferedChatCompletionResult,
        *,
        generation_id: str | None,
        started_at: float,
    ) -> TrackedBufferedChatCompletionResult:
        if generation_id is not None:
            async with self._required_session_factory()() as session:
                await self._generation_recorder.record_buffered_success(
                    session,
                    generation_id=generation_id,
                    selected_model=result.model,
                    message=result.message,
                    started_at=result.execution_started_at or started_at,
                    routing_selection=result.routing_selection,
                )
        return TrackedBufferedChatCompletionResult(
            request_id=result.request_id,
            model=result.model,
            message=result.message,
            generation_id=generation_id,
        )

    async def _streaming_result(
        self,
        result: StreamingChatCompletionResult,
        *,
        generation_id: str | None,
        started_at: float,
    ) -> TrackedStreamingChatCompletionResult:
        events = result.events
        if generation_id is not None:
            async with self._required_session_factory()() as session:
                provider_call_id = await self._generation_recorder.record_stream_start(
                    session,
                    generation_id=generation_id,
                    selected_model=result.model,
                    started_at=result.execution_started_at or started_at,
                    routing_selection=result.routing_selection,
                )
            events = self._track_stream_events(
                events,
                generation_id=generation_id,
                provider_call_id=provider_call_id,
            )
        return TrackedStreamingChatCompletionResult(
            request_id=result.request_id,
            model=result.model,
            events=events,
            include_usage=result.include_usage,
            generation_id=generation_id,
        )

    async def _track_stream_events(
        self,
        events: AsyncIterator[dict[str, object]],
        *,
        generation_id: str,
        provider_call_id: str,
    ) -> AsyncIterator[dict[str, object]]:
        status = "failed"
        error_code: str | None = "stream_interrupted"
        error_message: str | None = None
        final_message: dict[str, object] | None = None
        try:
            async for event in events:
                if event.get("type") == "error":
                    status = "failed"
                    error_code = "provider_execution_failed"
                    error_message = _stream_error_message()
                elif event.get("type") == "done":
                    message = event.get("message")
                    if isinstance(message, dict):
                        final_message = message
                        if message.get("stopReason") in {"error", "aborted"}:
                            status = "failed"
                            error_code = "provider_execution_failed"
                            error_message = _stream_error_message()
                        else:
                            status = "completed"
                            error_code = None
                            error_message = None
                    else:
                        status = "completed"
                        error_code = None
                        error_message = None
                yield event
        except ProviderExecutionError as exc:
            status = "failed"
            error_code = exc.code
            error_message = (
                _stream_interrupted_message()
                if exc.code == "stream_interrupted"
                else _stream_error_message()
            )
            raise
        except RuntimeError:
            status = "failed"
            error_code = "provider_execution_failed"
            error_message = _stream_error_message()
            raise
        except asyncio.CancelledError:
            status = "failed"
            error_code = "stream_interrupted"
            error_message = _stream_interrupted_message()
            raise
        finally:
            if error_message is None and status != "completed":
                error_message = _stream_interrupted_message()
            async with self._required_session_factory()() as session:
                await self._generation_recorder.record_stream_end(
                    session,
                    generation_id=generation_id,
                    provider_call_id=provider_call_id,
                    status=status,
                    message=final_message,
                    error_code=error_code,
                    error_message=error_message,
                )

    def _required_session_factory(self) -> async_sessionmaker[AsyncSession]:
        if self._session_factory is None:
            raise RuntimeError("Database session factory is not configured.")
        return self._session_factory


def _bearer_token(value: str | None) -> str | None:
    prefix = "Bearer "
    if value is None or not value.startswith(prefix):
        return None
    token = value.removeprefix(prefix).strip()
    return token or None


def _auth_error_result() -> ChatCompletionErrorResult:
    return ChatCompletionErrorResult(
        status_code=401,
        message="Missing or invalid API key.",
        error_type="authentication_error",
        param=None,
        code="invalid_api_key",
    )


def _stream_error_message() -> str:
    return "Provider execution failed."


def _stream_interrupted_message() -> str:
    return "Stream ended before a final assistant message was received."
