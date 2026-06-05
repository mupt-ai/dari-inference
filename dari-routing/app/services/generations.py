"""Generation and provider-call recording for the routing service."""

from __future__ import annotations

from datetime import UTC, datetime
from time import monotonic

from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.db import RoutingGeneration, RoutingProviderCall
from agent_host.domain import generate_prefixed_id
from app.adapters.egress_openai_chat import usage_payload
from app.core.model_registry import resolve_public_model
from app.schemas.openai_chat import ChatCompletionRequest
from app.schemas.routing import RoutingSelectionMetadata
from app.services.routing_keys import RoutingAuthContext


class RoutingGenerationRecorder:
    """Persist request/provider-call metadata without storing prompt content."""

    async def create_generation(
        self,
        session: AsyncSession,
        *,
        auth_context: RoutingAuthContext,
        request_id: str,
        payload: ChatCompletionRequest,
    ) -> RoutingGeneration:
        """Create a running generation row for one inbound request."""
        generation = RoutingGeneration(
            id=generate_prefixed_id("rgen"),
            request_id=request_id,
            user_id=auth_context.user_id,
            api_key_id=auth_context.api_key_id,
            requested_model=payload.model,
            selected_model=None,
            status="running",
            stream=payload.stream,
            metadata_json=_request_metadata(payload),
        )
        session.add(generation)
        await session.commit()
        return generation

    async def mark_error(
        self,
        session: AsyncSession,
        *,
        generation_id: str,
        code: str,
        message: str,
        selected_model: str | None = None,
        started_at: float | None = None,
        routing_selection: RoutingSelectionMetadata | None = None,
    ) -> None:
        """Mark a generation as failed."""
        generation = await session.get(RoutingGeneration, generation_id)
        if generation is None:
            return
        if routing_selection is not None:
            _apply_routing_selection(
                session,
                generation=generation,
                generation_id=generation_id,
                selection=routing_selection,
            )
        generation.status = "failed"
        generation.selected_model = selected_model
        generation.error_code = code
        generation.error_message = message
        generation.completed_at = datetime.now(tz=UTC)
        if selected_model is not None:
            session.add(
                _provider_call(
                    generation_id=generation_id,
                    selected_model=selected_model,
                    status="failed",
                    usage=None,
                    started_at=started_at,
                    error_code=code,
                    error_message=message,
                )
            )
        await session.commit()

    async def record_buffered_success(
        self,
        session: AsyncSession,
        *,
        generation_id: str,
        selected_model: str,
        message: dict[str, object],
        started_at: float,
        routing_selection: RoutingSelectionMetadata | None = None,
    ) -> None:
        """Record a completed non-streaming provider call."""
        generation = await session.get(RoutingGeneration, generation_id)
        if generation is None:
            return
        if routing_selection is not None:
            _apply_routing_selection(
                session,
                generation=generation,
                generation_id=generation_id,
                selection=routing_selection,
            )
        usage = usage_payload(message)
        generation.status = "completed"
        generation.selected_model = selected_model
        generation.prompt_tokens = usage["prompt_tokens"]
        generation.completion_tokens = usage["completion_tokens"]
        generation.total_tokens = usage["total_tokens"]
        generation.completed_at = datetime.now(tz=UTC)
        session.add(
            _provider_call(
                generation_id=generation_id,
                selected_model=selected_model,
                status="completed",
                usage=usage,
                started_at=started_at,
            )
        )
        await session.commit()

    async def record_stream_start(
        self,
        session: AsyncSession,
        *,
        generation_id: str,
        selected_model: str,
        started_at: float,
        routing_selection: RoutingSelectionMetadata | None = None,
    ) -> str:
        """Record the running provider call for a streaming response."""
        generation = await session.get(RoutingGeneration, generation_id)
        if generation is None:
            return ""
        if routing_selection is not None:
            _apply_routing_selection(
                session,
                generation=generation,
                generation_id=generation_id,
                selection=routing_selection,
            )
        generation.selected_model = selected_model
        provider_call = _provider_call(
            generation_id=generation_id,
            selected_model=selected_model,
            status="running",
            usage=None,
            started_at=started_at,
        )
        session.add(provider_call)
        await session.commit()
        return provider_call.id

    async def record_stream_end(
        self,
        session: AsyncSession,
        *,
        generation_id: str,
        provider_call_id: str,
        status: str,
        message: dict[str, object] | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> None:
        """Finalize the generation and provider call for a streaming response."""
        now = datetime.now(tz=UTC)
        usage = usage_payload(message) if message is not None else None
        generation = await session.get(RoutingGeneration, generation_id)
        if generation is not None:
            generation.status = status
            generation.completed_at = now
            if usage is not None:
                generation.prompt_tokens = usage["prompt_tokens"]
                generation.completion_tokens = usage["completion_tokens"]
                generation.total_tokens = usage["total_tokens"]
            if error_message is not None:
                generation.error_code = error_code or "provider_execution_failed"
                generation.error_message = error_message

        provider_call = (
            await session.get(RoutingProviderCall, provider_call_id)
            if provider_call_id
            else None
        )
        if provider_call is not None:
            provider_call.status = status
            provider_call.completed_at = now
            provider_call.latency_ms = _elapsed_ms(provider_call.created_at)
            if usage is not None:
                provider_call.prompt_tokens = usage["prompt_tokens"]
                provider_call.completion_tokens = usage["completion_tokens"]
                provider_call.total_tokens = usage["total_tokens"]
            if error_message is not None:
                provider_call.error_code = error_code or "provider_execution_failed"
                provider_call.error_message = error_message
        await session.commit()


def _apply_routing_selection(
    session: AsyncSession,
    *,
    generation: RoutingGeneration,
    generation_id: str,
    selection: RoutingSelectionMetadata,
) -> None:
    metadata = dict(generation.metadata_json or {})
    metadata["routing_selection"] = {
        "virtual_model": selection.virtual_model,
        "selector_model": selection.selector_model,
        "requested_candidates": list(selection.requested_candidates),
        "effective_candidates": list(selection.effective_candidates),
        "ranked_models": list(selection.ranked_models),
        "selected_model": selection.selected_model,
    }
    generation.metadata_json = metadata
    generation.selected_model = selection.selected_model
    session.add(
        _provider_call(
            generation_id=generation_id,
            selected_model=selection.selector_model,
            status="completed",
            usage=usage_payload(selection.selector_message),
            started_at=selection.selector_started_at,
            purpose="routing_selection",
            metadata_json={
                "public_model": selection.selector_model,
                "virtual_model": selection.virtual_model,
                "effective_candidates": list(selection.effective_candidates),
                "ranked_models": list(selection.ranked_models),
                "selected_model": selection.selected_model,
            },
        )
    )


def _request_metadata(payload: ChatCompletionRequest) -> dict[str, object]:
    metadata: dict[str, object] = {}
    if payload.metadata is not None:
        metadata["request_metadata"] = payload.metadata
    if payload.user is not None:
        metadata["user"] = payload.user
    if payload.stream_options is not None:
        metadata["stream_options"] = payload.stream_options.model_dump()
    if payload.routing is not None:
        metadata["routing"] = {
            "candidate_models": list(payload.routing.candidate_models or ()),
            "has_instructions": bool(payload.routing.instructions),
        }
    return metadata


def _provider_call(
    *,
    generation_id: str,
    selected_model: str,
    status: str,
    usage: dict[str, int] | None,
    started_at: float | None,
    purpose: str = "model_execution",
    error_code: str | None = None,
    error_message: str | None = None,
    metadata_json: dict[str, object] | None = None,
) -> RoutingProviderCall:
    resolved_model = resolve_public_model(selected_model)
    return RoutingProviderCall(
        id=generate_prefixed_id("rpcall"),
        generation_id=generation_id,
        purpose=purpose,
        provider=resolved_model.provider,
        api=resolved_model.api,
        model=resolved_model.model_id,
        status=status,
        prompt_tokens=None if usage is None else usage["prompt_tokens"],
        completion_tokens=None if usage is None else usage["completion_tokens"],
        total_tokens=None if usage is None else usage["total_tokens"],
        latency_ms=(
            None if started_at is None else _elapsed_ms_from_monotonic(started_at)
        ),
        error_code=error_code,
        error_message=error_message,
        metadata_json=metadata_json or {"public_model": selected_model},
    )


def _elapsed_ms_from_monotonic(started_at: float) -> int:
    return max(0, int((monotonic() - started_at) * 1000))


def _elapsed_ms(created_at: datetime | None) -> int | None:
    if created_at is None:
        return None
    now = datetime.now() if created_at.tzinfo is None else datetime.now(tz=UTC)
    return max(0, int((now - created_at).total_seconds() * 1000))
