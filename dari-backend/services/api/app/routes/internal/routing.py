"""Internal routes used by the routing runtime."""

from __future__ import annotations

import secrets

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    CostEventService,
    EvalService,
    ModelRouterService,
    OrganizationCredentialNotFoundError,
    OrganizationNotFoundError,
    RoutingRequestLogService,
    RoutingConversationTitleService,
)
from agent_host.contracts import (
    RecordRoutingUsagePayload,
    RecordRoutingUsageResponseBody,
    ResolveRouterPayload,
    ResolveRouterPrefixHitBody,
    ResolveRouterResponseBody,
    RoutingConversationTitleIngestPayload,
    RoutingConversationTitleIngestResponseBody,
    RoutingConversationTitleClaimPayload,
    RoutingConversationTitleClaimReleasePayload,
    RoutingConversationTitleClaimReleaseResponseBody,
    RoutingConversationTitleClaimResponseBody,
    RoutingPendingLeaseIngestPayload,
    RoutingPendingLeaseIngestResponseBody,
    RoutingPrefixStateIngestPayload,
    RoutingPrefixStateIngestResponseBody,
    RoutingRequestIngestPayload,
    RoutingRequestIngestResponseBody,
)
from agent_host.execution import RoutingUsageRecorder, SubscriptionOAuthProviderError
from app.dependencies import (
    get_app_settings,
    get_cost_event_service,
    get_db_session,
    get_eval_service,
    get_model_router_service,
    get_routing_request_log_service,
    get_routing_conversation_title_service,
    get_routing_usage_recorder,
)
from app.settings import Settings

router = APIRouter(prefix="/internal/routing", tags=["internal-routing"])

ROUTING_INGEST_MAX_BYTES = 64 * 1024 * 1024


def _require_internal_token(settings: Settings, internal_token: str | None) -> None:
    if not settings.routing_internal_token:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Routing internal auth is not configured.",
        )
    if internal_token is None or not secrets.compare_digest(
        internal_token, settings.routing_internal_token
    ):
        raise HTTPException(
            status_code=401, detail="Missing or invalid internal token."
        )


@router.post("/routers/{router_id}/resolve", response_model=ResolveRouterResponseBody)
async def resolve_model_router(
    router_id: str,
    payload: ResolveRouterPayload,
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_db_session),
    service: ModelRouterService = Depends(get_model_router_service),
    eval_service: EvalService = Depends(get_eval_service),
    cost_event_service: CostEventService = Depends(get_cost_event_service),
) -> ResolveRouterResponseBody:
    _require_internal_token(settings, internal_token)

    try:
        if payload.api_key is not None:
            resolved = await service.resolve_router(
                session,
                router_id=router_id,
                plaintext_api_key=payload.api_key,
                prefix_hashes=payload.prefix_hashes,
                client_harness=payload.client_harness,
            )
        elif payload.organization_id is not None:
            resolved = await service.resolve_router_for_organization(
                session,
                router_id=router_id,
                organization_id=payload.organization_id,
                user_id=payload.user_id,
                prefix_hashes=payload.prefix_hashes,
                client_harness=payload.client_harness,
            )
        else:
            raise HTTPException(
                status_code=400,
                detail="Either api_key or organization_id is required.",
            )
    except (
        OrganizationCredentialNotFoundError,
        OrganizationNotFoundError,
        RuntimeError,
        SubscriptionOAuthProviderError,
        ValueError,
    ) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if resolved is None:
        raise HTTPException(
            status_code=401, detail="Missing or invalid router/API key."
        )
    # Only direct API-key callers are billed and credit-gated by the routing
    # runtime; agent-session resolves (by organization id) are billed by the
    # session worker, so skip the credit aggregation for them.
    credit_exhausted = False
    org_credits_exhausted = False
    if payload.api_key is not None:
        org_credits_exhausted = (
            await cost_event_service.is_organization_credit_exhausted(
                session, organization_id=resolved.organization_id
            )
        )
        if any(
            source == "managed" for source in resolved.provider_key_sources.values()
        ):
            credit_exhausted = org_credits_exhausted
    public_eval_catalog = None
    if payload.include_public_eval_catalog:
        public_eval_catalog = await eval_service.resolve_public_catalog(
            session,
            model_configs=resolved.model_configs,
        )
    return ResolveRouterResponseBody(
        router_id=resolved.router_id,
        organization_id=resolved.organization_id,
        api_key_id=resolved.api_key_id,
        attributed_user_id=resolved.attributed_user_id,
        enabled_models=list(resolved.enabled_models),
        provider_keys=resolved.provider_keys,
        provider_key_sources=resolved.provider_key_sources,
        zdr=resolved.zdr,
        speculative_routing=resolved.speculative_routing,
        primary_retries=resolved.primary_retries,
        model_fallback_enabled=resolved.model_fallback_enabled,
        fallback_requires_different_provider=(
            resolved.fallback_requires_different_provider
        ),
        eval_score_imputation=resolved.eval_score_imputation,
        credit_exhausted=credit_exhausted,
        org_credits_exhausted=org_credits_exhausted,
        routing_strategy=resolved.routing_strategy,
        custom_config=(
            resolved.custom_config.to_json()
            if resolved.custom_config is not None
            else None
        ),
        model_thinking_levels=resolved.model_thinking_levels,
        fast_models=list(resolved.fast_models),
        model_prices={
            model: {
                "input": cost.input,
                "output": cost.output,
                "cached_input": cost.cached_input,
                "cache_write": cost.cache_write,
            }
            for model, cost in resolved.model_prices.items()
        },
        model_configs={
            model: {
                "provider": config.provider,
                "native_model_id": config.native_model_id,
                "api": config.api,
                "base_url": config.base_url,
                "context_window": config.context_window,
                "max_output_tokens": config.max_output_tokens,
                "supported_thinking_levels": list(config.supported_thinking_levels)
                if config.supported_thinking_levels is not None
                else None,
                "default_thinking_level": config.default_thinking_level,
                "average_output_tokens": config.average_output_tokens,
                "cost": {
                    "input": config.cost.input,
                    "output": config.cost.output,
                    "cached_input": config.cost.cached_input,
                    "cache_write": config.cost.cache_write,
                },
                "supports_managed_key": config.supports_managed_key,
                "fast_mode": config.fast_mode,
                "fast_mode_cost": (
                    {
                        "input": config.fast_mode_cost.input,
                        "output": config.fast_mode_cost.output,
                        "cached_input": config.fast_mode_cost.cached_input,
                        "cache_write": config.fast_mode_cost.cache_write,
                    }
                    if config.fast_mode_cost is not None
                    else None
                ),
            }
            for model, config in resolved.model_configs.items()
        },
        evals=[
            {
                "id": eval_record.id,
                "name": eval_record.name,
                "description": eval_record.description,
                "min_score": eval_record.min_score,
                "max_score": eval_record.max_score,
                "scores": [
                    {
                        "model_id": score.model_id,
                        "score": score.score,
                        "notes": score.notes,
                        "thinking_level": score.thinking_level,
                    }
                    for score in eval_record.scores
                ],
            }
            for eval_record in resolved.evals
        ],
        public_eval_catalog=(
            None
            if public_eval_catalog is None
            else [
                {
                    "id": card.id,
                    "name": card.name,
                    "description": card.description,
                    "min_score": card.min_score,
                    "max_score": card.max_score,
                    "source_id": card.source_id,
                    "source_name": card.source_name,
                    "source_url": card.source_url,
                    "harness": card.harness,
                    "updated_at": card.updated_at,
                    "scores": [
                        {
                            "model_id": score.model_id,
                            "score": score.score,
                            "notes": score.notes,
                            "thinking_level": score.thinking_level,
                            "source_row_name": score.source_row_name,
                            "source_date": score.source_date,
                            "last_synced_at": score.last_synced_at,
                            "sample_count": score.sample_count,
                        }
                        for score in card.scores
                    ],
                }
                for card in public_eval_catalog
            ]
        ),
        prefix_hits=[
            ResolveRouterPrefixHitBody(
                hash=hit.hash,
                loose_hash=hit.loose_hash,
                conversation_id=hit.conversation_id,
                model=hit.model,
                next_model=hit.next_model,
                next_reasoning_effort=hit.next_reasoning_effort,
                message_depth=hit.message_depth,
                block_depth=hit.block_depth,
                provider_block_depth=hit.provider_block_depth,
                prompt_anchor_depth=hit.prompt_anchor_depth,
                prompt_tokens=hit.prompt_tokens,
                benchmark_replay_depth=hit.benchmark_replay_depth,
                input_tokens=hit.input_tokens,
                cache_read_tokens=hit.cache_read_tokens,
                cache_write_tokens=hit.cache_write_tokens,
                tool_choice_fp=hit.tool_choice_fp,
                response_format_fp=hit.response_format_fp,
                reasoning_bucket=hit.reasoning_bucket,
                lease_turns_remaining=hit.lease_turns_remaining,
                pending_lease_model=hit.pending_lease_model,
                pending_lease_reasoning_effort=hit.pending_lease_reasoning_effort,
                pending_lease_turns=hit.pending_lease_turns,
                pending_lease_reason=hit.pending_lease_reason,
                pending_lease_output_text=hit.pending_lease_output_text,
                reason=hit.reason,
                updated_at=hit.updated_at,
            )
            for hit in resolved.prefix_hits
        ],
    )


@router.post(
    "/requests",
    response_model=RoutingRequestIngestResponseBody,
    status_code=status.HTTP_202_ACCEPTED,
)
async def ingest_routing_request(
    payload: RoutingRequestIngestPayload,
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    content_length: int | None = Header(default=None, alias="Content-Length"),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_db_session),
    service: RoutingRequestLogService | None = Depends(get_routing_request_log_service),
) -> RoutingRequestIngestResponseBody:
    _require_internal_token(settings, internal_token)
    if service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Routing log storage is not configured.",
        )
    # The size cap relies on Content-Length, so chunked bodies that omit it
    # are rejected outright; the routing-service reporter always sends it.
    if content_length is None:
        raise HTTPException(
            status_code=status.HTTP_411_LENGTH_REQUIRED,
            detail="Content-Length is required.",
        )
    if content_length > ROUTING_INGEST_MAX_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Routing ingest payload exceeds the size limit.",
        )
    try:
        result = await service.record_request(session, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return RoutingRequestIngestResponseBody(id=result.id)


@router.post(
    "/prefix-entries",
    response_model=RoutingPrefixStateIngestResponseBody,
    status_code=status.HTTP_202_ACCEPTED,
)
async def ingest_routing_prefix_state(
    payload: RoutingPrefixStateIngestPayload,
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_db_session),
    service: RoutingRequestLogService | None = Depends(get_routing_request_log_service),
) -> RoutingPrefixStateIngestResponseBody:
    """Synchronously persist one turn's prefix state ahead of its report.

    The routing runtime holds the response's terminal marker on this write,
    so it must stay small and fast: no blobs, one bounded transaction.
    """
    _require_internal_token(settings, internal_token)
    if service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Routing log storage is not configured.",
        )
    try:
        applied = await service.record_prefix_state(session, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return RoutingPrefixStateIngestResponseBody(applied=applied)


@router.post(
    "/prefix-entries/pending-lease",
    response_model=RoutingPendingLeaseIngestResponseBody,
)
async def ingest_routing_pending_lease(
    payload: RoutingPendingLeaseIngestPayload,
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_db_session),
    service: RoutingRequestLogService | None = Depends(get_routing_request_log_service),
) -> RoutingPendingLeaseIngestResponseBody:
    """Stamp or clear a conversation's prefetched lease decision."""
    _require_internal_token(settings, internal_token)
    if service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Routing log storage is not configured.",
        )
    updated = await service.record_pending_lease(session, payload)
    return RoutingPendingLeaseIngestResponseBody(updated_rows=updated)


@router.post(
    "/conversation-title-claims",
    response_model=RoutingConversationTitleClaimResponseBody,
)
async def claim_routing_conversation_title(
    payload: RoutingConversationTitleClaimPayload,
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_db_session),
    service: RoutingConversationTitleService | None = Depends(
        get_routing_conversation_title_service
    ),
) -> RoutingConversationTitleClaimResponseBody:
    _require_internal_token(settings, internal_token)
    if service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Routing log storage is not configured.",
        )
    claim = await service.claim(session, payload)
    return RoutingConversationTitleClaimResponseBody(
        claim_token=None if claim is None else claim.token,
    )


@router.post(
    "/conversation-title-claims/release",
    response_model=RoutingConversationTitleClaimReleaseResponseBody,
)
async def release_routing_conversation_title_claim(
    payload: RoutingConversationTitleClaimReleasePayload,
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_db_session),
    service: RoutingConversationTitleService | None = Depends(
        get_routing_conversation_title_service
    ),
) -> RoutingConversationTitleClaimReleaseResponseBody:
    _require_internal_token(settings, internal_token)
    if service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Routing log storage is not configured.",
        )
    return RoutingConversationTitleClaimReleaseResponseBody(
        released=await service.release(session, payload.claim_token)
    )


@router.post(
    "/requests/{request_id}/conversation-title",
    response_model=RoutingConversationTitleIngestResponseBody,
)
async def ingest_routing_conversation_title(
    request_id: str,
    payload: RoutingConversationTitleIngestPayload,
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_db_session),
    service: RoutingConversationTitleService | None = Depends(
        get_routing_conversation_title_service
    ),
) -> RoutingConversationTitleIngestResponseBody:
    _require_internal_token(settings, internal_token)
    if service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Routing log storage is not configured.",
        )
    if payload.claim_token is None:
        updated = await service.complete_legacy(
            session,
            request_id=request_id,
            title=payload.title,
        )
    else:
        updated = await service.complete(
            session,
            request_id=request_id,
            claim_token=payload.claim_token,
            title=payload.title,
        )
    return RoutingConversationTitleIngestResponseBody(updated=updated)


@router.post("/usage", response_model=RecordRoutingUsageResponseBody)
async def record_routing_usage(
    payload: RecordRoutingUsagePayload,
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
    recorder: RoutingUsageRecorder = Depends(get_routing_usage_recorder),
) -> RecordRoutingUsageResponseBody:
    """Bill one routed LLM call made with a Dari-managed provider key."""
    _require_internal_token(settings, internal_token)
    return RecordRoutingUsageResponseBody(
        event_id=await recorder.record_llm_call(payload)
    )
