"""Internal routes used by the routing runtime."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    CostEventService,
    EvalService,
    ModelRouterService,
    OrganizationCredentialNotFoundError,
    OrganizationNotFoundError,
    LinkGrantUnavailableError,
    PersonalSubscriptionUnavailableError,
    RoutingRequestLogService,
)
from agent_host.contracts import (
    ResolveRouterPayload,
    ResolveRouterPrefixHitBody,
    ResolveRouterResponseBody,
    RoutingRequestIngestPayload,
    RoutingRequestIngestResponseBody,
)
from agent_host.execution import (
    SubscriptionOAuthProviderError,
)
from app.dependencies import (
    require_internal_token,
    get_app_settings,
    get_cost_event_service,
    get_db_session,
    get_eval_service,
    get_model_router_service,
    get_routing_request_log_service,
)
from app.settings import Settings
from agent_host.application.routing_model_catalog import RouterModelExecutionConfig

router = APIRouter(prefix="/internal/routing", tags=["internal-routing"])

ROUTING_INGEST_MAX_BYTES = 64 * 1024 * 1024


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
    require_internal_token(settings, internal_token)

    # This route owns a read-only resolve transaction except for credential/API
    # key stamps. Persist irreversible OAuth rotation immediately, not at the end
    # of preparation where a later SQL error could already abort the transaction.
    session.info["organization_credential_refresh_commit"] = session.commit
    try:
        try:
            resolved = None
            if payload.api_key is not None:
                resolved = await service.resolve_router(
                    session,
                    router_id=router_id,
                    plaintext_api_key=payload.api_key,
                    prefix_hashes=payload.prefix_hashes,
                    conversation_id=payload.conversation_id,
                    client_harness=payload.client_harness,
                )
            elif (grant := payload.link_grant) is not None:
                # The routing service authenticated the grant by its token and
                # checked its liveness and budget.
                resolved = await service.resolve_link_router(
                    session,
                    router_id=router_id,
                    grant_id=grant.id,
                    pins=None
                    if grant.pins is None
                    else [(pin.model, pin.thinking) for pin in grant.pins],
                    tags=grant.tags,
                    credential_ids=grant.credential_ids,
                    prefix_hashes=payload.prefix_hashes,
                    conversation_id=payload.conversation_id,
                    client_harness=payload.client_harness,
                )
        finally:
            session.info.pop("organization_credential_refresh_commit", None)
    except PersonalSubscriptionUnavailableError as exc:
        resets_at = getattr(exc, "resets_at", None)
        raise HTTPException(
            status_code=status.HTTP_424_FAILED_DEPENDENCY,
            detail={
                "code": exc.code,
                "message": str(exc),
                **({} if resets_at is None else {"resets_at": resets_at.isoformat()}),
                **(exc.link if isinstance(exc, LinkGrantUnavailableError) else {}),
            },
        ) from exc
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
    # Persist refreshed tokens/usage stamps and release refresh locks before
    # catalog and credit work. The resolver flushes but never commits caller work.
    await session.commit()
    public_eval_catalog = None
    if payload.include_public_eval_catalog or (
        resolved.eval_score_imputation and resolved.evals
    ):
        # Public evals calibrate imputation without becoming selector imports.
        public_eval_catalog = await eval_service.resolve_public_catalog(
            session,
            model_configs=resolved.model_configs,
        )
    # The grant-minus-cost gate. Own-key requests owe the router fee too, so
    # only models a personal subscription serves keep serving once it trips.
    credit_exhausted = await cost_event_service.is_organization_credit_exhausted(
        session, organization_id=resolved.organization_id
    )
    autorouting_enabled = await cost_event_service.is_organization_autorouting_allowed(
        session, organization_id=resolved.organization_id
    )
    return ResolveRouterResponseBody(
        router_id=resolved.router_id,
        organization_id=resolved.organization_id,
        api_key_id=resolved.api_key_id,
        attributed_user_id=resolved.attributed_user_id,
        enabled_models=list(resolved.enabled_models),
        provider_keys=resolved.provider_keys,
        provider_auth=resolved.provider_auth,
        provider_key_sources=resolved.provider_key_sources,
        provider_credentials=resolved.provider_credentials,
        link_grant_id=resolved.link_grant_id,
        link_models=(
            None if resolved.link_models is None else list(resolved.link_models)
        ),
        link_key_credential_ids=resolved.link_key_credential_ids,
        link_granted=resolved.link_granted,
        link_unserved=resolved.link_unserved,
        link_held=resolved.link_held,
        link_pins=resolved.link_pins,
        link_tags=resolved.link_tags,
        zdr=resolved.zdr,
        speculative_routing=resolved.speculative_routing,
        session_pinning=resolved.session_pinning,
        native_compaction=resolved.native_compaction,
        primary_retries=resolved.primary_retries,
        eval_score_imputation=resolved.eval_score_imputation,
        image_capability_filtering=resolved.image_capability_filtering,
        allow_long_context=resolved.allow_long_context,
        lease_context_enabled=resolved.lease_context_enabled,
        selector_image_input_enabled=resolved.selector_image_input_enabled,
        credit_exhausted=credit_exhausted,
        autorouting_enabled=autorouting_enabled,
        routing_strategy=resolved.routing_strategy,
        custom_config=(
            resolved.custom_config.to_json()
            if resolved.custom_config is not None
            else None
        ),
        role_models=resolved.role_models.to_json(),
        role_prompts=resolved.role_prompts.to_json(),
        model_thinking_levels=resolved.model_thinking_levels,
        fast_models=list(resolved.fast_models),
        model_prices={
            model: {
                "input": cost.input,
                "output": cost.output,
                "cached_input": cost.cached_input,
                "cache_write": cost.cache_write,
                "tiers": cost.tiers,
            }
            for model, cost in resolved.model_prices.items()
        },
        model_configs={
            model: _model_config_body(config)
            for model, config in resolved.model_configs.items()
        },
        model_fallbacks={
            model: [
                {
                    "config": _model_config_body(fallback.config),
                    "subscription": fallback.subscription,
                }
                for fallback in fallbacks
            ]
            for model, fallbacks in resolved.model_fallbacks.items()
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
                            "cost_per_task_usd": score.cost_per_task_usd,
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
                provider=hit.provider,
                next_model=hit.next_model,
                next_reasoning_effort=hit.next_reasoning_effort,
                message_depth=hit.message_depth,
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
    require_internal_token(settings, internal_token)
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


def _model_config_body(config: RouterModelExecutionConfig) -> dict[str, Any]:
    return {
        "provider": config.provider,
        "native_model_id": config.native_model_id,
        "api": config.api,
        "base_url": config.base_url,
        "context_window": config.context_window,
        "standard_context_limit": config.standard_context_limit,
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
            "tiers": config.cost.tiers,
        },
        "supports_managed_key": config.supports_managed_key,
        "fast_mode": config.fast_mode,
        "fast_mode_cost": (
            {
                "input": config.fast_mode_cost.input,
                "output": config.fast_mode_cost.output,
                "cached_input": config.fast_mode_cost.cached_input,
                "cache_write": config.fast_mode_cost.cache_write,
                "tiers": config.fast_mode_cost.tiers,
            }
            if config.fast_mode_cost is not None
            else None
        ),
    }
