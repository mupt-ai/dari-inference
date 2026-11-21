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
    OrganizationCredentialService,
    OrganizationNotFoundError,
    LinkGrantUnavailableError,
    PersonalSubscriptionUnavailableError,
    RoutingRequestLogService,
    RoutingConversationTitleService,
)
from agent_host.contracts import (
    AutoRouterAuthorizePayload,
    AutoRouterAuthorizeResponseBody,
    RecordRoutingUsagePayload,
    RecordRoutingUsageResponseBody,
    ResolveRouterPayload,
    ResolveRouterPrefixHitBody,
    ResolveRouterResponseBody,
    RoutingConversationTitleIngestPayload,
    RoutingConversationTitleIngestResponseBody,
    RoutingConversationTitleEligibilityPayload,
    RoutingConversationTitleEligibilityResponseBody,
    RoutingLeaseAppliedResponseBody,
    RoutingLeaseBody,
    RoutingLeaseKeyPayload,
    RoutingLeaseLookupResponseBody,
    RoutingLeasePrunePayload,
    RoutingLeasePruneResponseBody,
    RoutingLeaseUpsertPayload,
    RoutingPendingLeaseIngestPayload,
    RoutingPendingLeaseIngestResponseBody,
    RoutingPrefixStateIngestPayload,
    RoutingPrefixStateIngestResponseBody,
    RoutingRequestIngestPayload,
    RoutingRequestIngestResponseBody,
    RoutingSessionPinBody,
    RoutingSessionPinLookupPayload,
    RoutingSessionPinLookupResponseBody,
    RoutingSessionPinUpsertPayload,
    RoutingSessionPinUpsertResponseBody,
    RoutingSubscriptionUnavailablePayload,
    RoutingSubscriptionUsagePayload,
    SubscriptionUsageWindow,
    RoutingSubscriptionUnavailableResponseBody,
    SubscriptionOAuthProvider,
)
from agent_host.contracts.routing_api import (
    RoutingNextSubscriptionPayload,
    RoutingNextSubscriptionResponseBody,
)
from agent_host.execution import (
    ClaudeSubscriptionRecovery,
    CodexSubscriptionRecovery,
    RoutingUsageRecorder,
    SubscriptionOAuthProviderError,
)
from app.dependencies import (
    require_internal_token,
    get_app_settings,
    get_claude_subscription_recovery,
    get_codex_subscription_recovery,
    get_cost_event_service,
    get_db_session,
    get_eval_service,
    get_model_router_service,
    get_organization_credential_service,
    get_routing_request_log_service,
    get_routing_conversation_title_service,
    get_routing_usage_recorder,
)
from app.settings import Settings
from agent_host.application.link import link_grant_has_available_subscription
from agent_host.application.organizations import OrganizationService
from agent_host.application.routing_model_catalog import RouterModelExecutionConfig
from agent_host.application.routing_request_costs import request_costs
from agent_host.application.routing_leases import (
    RoutingLeaseValue,
    delete_routing_lease,
    lookup_routing_lease,
    prune_routing_leases,
    upsert_routing_lease,
)
from agent_host.application.routing_session_pins import (
    lookup_session_pin,
    upsert_session_pin,
)
from agent_host.contracts.routing_request_costs_api import (
    RoutingRequestCostsPayload,
    RoutingRequestCostsResponse,
)
from app.dependencies import get_organization_service

router = APIRouter(prefix="/internal/routing", tags=["internal-routing"])

ROUTING_INGEST_MAX_BYTES = 64 * 1024 * 1024


@router.post("/request-costs", response_model=RoutingRequestCostsResponse)
async def get_routing_request_costs(
    payload: RoutingRequestCostsPayload,
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_db_session),
    organizations: OrganizationService = Depends(get_organization_service),
) -> RoutingRequestCostsResponse:
    require_internal_token(settings, internal_token)
    result = await request_costs(session, organizations, payload)
    if result is None:
        raise HTTPException(status_code=401, detail="Invalid routing API key.")
    return result


@router.post("/auto-router/authorize", response_model=AutoRouterAuthorizeResponseBody)
async def authorize_auto_router(
    payload: AutoRouterAuthorizePayload,
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_db_session),
    organizations: OrganizationService = Depends(get_organization_service),
    cost_event_service: CostEventService = Depends(get_cost_event_service),
) -> AutoRouterAuthorizeResponseBody:
    """Authorize one Auto Router API call.

    Selection runs no model on the caller's credentials, so unlike resolve this
    never touches a router or its provider credentials.
    """
    require_internal_token(settings, internal_token)
    auth = await organizations.authenticate_api_key(
        session, plaintext_key=payload.api_key, required_key_type=None
    )
    if auth is None:
        raise HTTPException(status_code=401, detail="Invalid Dari API key.")
    return AutoRouterAuthorizeResponseBody(
        organization_id=auth.organization_id,
        autorouting_enabled=await cost_event_service.is_organization_autorouting_allowed(
            session, organization_id=auth.organization_id
        ),
        credit_exhausted=await cost_event_service.is_organization_credit_exhausted(
            session, organization_id=auth.organization_id
        ),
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
    require_internal_token(settings, internal_token)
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
    require_internal_token(settings, internal_token)
    if service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Routing log storage is not configured.",
        )
    updated = await service.record_pending_lease(session, payload)
    return RoutingPendingLeaseIngestResponseBody(updated_rows=updated)


@router.post(
    "/session-pins/lookup",
    response_model=RoutingSessionPinLookupResponseBody,
)
async def lookup_routing_session_pin(
    payload: RoutingSessionPinLookupPayload,
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_db_session),
) -> RoutingSessionPinLookupResponseBody:
    """Return the pin held under one pin key, or null when it has none."""
    require_internal_token(settings, internal_token)
    pin = await lookup_session_pin(
        session,
        router_id=payload.router_id,
        pin_key=payload.pin_key,
    )
    return RoutingSessionPinLookupResponseBody(
        pin=(
            None
            if pin is None
            else RoutingSessionPinBody(
                model=pin.model,
                reasoning_effort=pin.reasoning_effort,
            )
        ),
    )


@router.post(
    "/session-pins",
    response_model=RoutingSessionPinUpsertResponseBody,
)
async def upsert_routing_session_pin(
    payload: RoutingSessionPinUpsertPayload,
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_db_session),
) -> RoutingSessionPinUpsertResponseBody:
    """Set the pin held under one pin key; the last write wins."""
    require_internal_token(settings, internal_token)
    try:
        await upsert_session_pin(
            session,
            router_id=payload.router_id,
            pin_key=payload.pin_key,
            model=payload.model,
            reasoning_effort=payload.reasoning_effort,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return RoutingSessionPinUpsertResponseBody(applied=True)


@router.post("/leases/lookup", response_model=RoutingLeaseLookupResponseBody)
async def lookup_router_lease(
    payload: RoutingLeaseKeyPayload,
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_db_session),
) -> RoutingLeaseLookupResponseBody:
    """Return the router's unexpired lease-store value under one key, or null."""
    require_internal_token(settings, internal_token)
    value = await lookup_routing_lease(
        session, router_id=payload.router_id, lease_key=payload.lease_key
    )
    return RoutingLeaseLookupResponseBody(
        lease=(
            None
            if value is None
            else RoutingLeaseBody(
                model=value.model,
                reasoning_effort=value.reasoning_effort,
                start_turn=value.start_turn,
                turns_remaining=value.turns_remaining,
                expires_at=value.expires_at,
            )
        ),
    )


@router.post("/leases", response_model=RoutingLeaseAppliedResponseBody)
async def upsert_router_lease(
    payload: RoutingLeaseUpsertPayload,
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_db_session),
) -> RoutingLeaseAppliedResponseBody:
    """Set the router's lease-store value under one key; the last write wins."""
    require_internal_token(settings, internal_token)
    try:
        await upsert_routing_lease(
            session,
            router_id=payload.router_id,
            lease_key=payload.lease_key,
            value=RoutingLeaseValue(
                model=payload.model,
                reasoning_effort=payload.reasoning_effort,
                start_turn=payload.start_turn,
                turns_remaining=payload.turns_remaining,
                expires_at=payload.expires_at,
            ),
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return RoutingLeaseAppliedResponseBody(applied=True)


@router.post("/leases/delete", response_model=RoutingLeaseAppliedResponseBody)
async def delete_router_lease(
    payload: RoutingLeaseKeyPayload,
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_db_session),
) -> RoutingLeaseAppliedResponseBody:
    """Remove the router's lease-store value under one key, if any."""
    require_internal_token(settings, internal_token)
    await delete_routing_lease(
        session, router_id=payload.router_id, lease_key=payload.lease_key
    )
    return RoutingLeaseAppliedResponseBody(applied=True)


@router.post("/leases/prune", response_model=RoutingLeasePruneResponseBody)
async def prune_router_leases(
    payload: RoutingLeasePrunePayload,
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_db_session),
) -> RoutingLeasePruneResponseBody:
    """Remove the router's expired lease-store values."""
    require_internal_token(settings, internal_token)
    pruned = await prune_routing_leases(session, router_id=payload.router_id)
    return RoutingLeasePruneResponseBody(pruned=pruned)


@router.post(
    "/subscriptions/unavailable",
    response_model=RoutingSubscriptionUnavailableResponseBody,
)
async def mark_subscription_unavailable(
    payload: RoutingSubscriptionUnavailablePayload,
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_db_session),
    credential_service: OrganizationCredentialService = Depends(
        get_organization_credential_service
    ),
    codex_recovery: CodexSubscriptionRecovery = Depends(
        get_codex_subscription_recovery
    ),
    claude_recovery: ClaudeSubscriptionRecovery = Depends(
        get_claude_subscription_recovery
    ),
) -> RoutingSubscriptionUnavailableResponseBody:
    """Hold a user's exhausted subscription, or one of its models, until it resets."""
    require_internal_token(settings, internal_token)
    hold = await credential_service.mark_user_oauth_unavailable(
        session,
        user_id=payload.user_id,
        provider=payload.oauth_provider,
        until=payload.unavailable_until,
        reason=payload.reason,
        credential_id=payload.credential_id,
        model=payload.model,
    )
    next_available = hold.next_available
    if (
        payload.model is None
        and payload.oauth_provider == SubscriptionOAuthProvider.OPENAI_CODEX
        and hold.credential_id is not None
    ):
        # Codex reports the real reset windows and can spend a banked reset.
        next_available = await codex_recovery.reconcile(
            session,
            user_id=payload.user_id,
            held_credential_id=hold.credential_id,
        )
    if (
        payload.model is None
        and payload.oauth_provider == SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE
        and hold.credential_id is not None
        and not next_available
    ):
        # Claude Code can spend a banked limit reset once the whole pool is held.
        next_available = await claude_recovery.reconcile(
            session, user_id=payload.user_id
        )
    if payload.model is None and payload.link_grant_id is not None:
        # A Link grant may only fail over among the plans the user granted.
        next_available = await link_grant_has_available_subscription(
            session,
            grant_id=payload.link_grant_id,
            provider=payload.oauth_provider,
        )
    return RoutingSubscriptionUnavailableResponseBody(
        updated=hold.updated,
        next_available=next_available,
    )


@router.post("/subscriptions/next", response_model=RoutingNextSubscriptionResponseBody)
async def next_subscription(
    payload: RoutingNextSubscriptionPayload,
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_db_session),
    service: ModelRouterService = Depends(get_model_router_service),
) -> RoutingNextSubscriptionResponseBody:
    """Serve the same request on another plan after persisting its quota hold."""
    require_internal_token(settings, internal_token)
    resolved = await service.next_subscription(
        session,
        user_id=payload.user_id,
        oauth_provider=payload.oauth_provider,
        model=payload.model,
        link_grant_id=payload.link_grant_id,
    )
    await session.commit()
    if resolved is None:
        return RoutingNextSubscriptionResponseBody()
    return RoutingNextSubscriptionResponseBody(
        credential_id=resolved.credential_id, api_key=resolved.value
    )


@router.post("/subscriptions/usage", status_code=204)
async def record_subscription_usage(
    payload: RoutingSubscriptionUsagePayload,
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_db_session),
    credential_service: OrganizationCredentialService = Depends(
        get_organization_credential_service
    ),
) -> None:
    """Store how much of its quota a user's subscription last reported used."""
    require_internal_token(settings, internal_token)
    await credential_service.record_user_oauth_usage(
        session,
        user_id=payload.user_id,
        credential_id=payload.credential_id,
        utilization=payload.utilization,
        resets_at=payload.resets_at,
        windows=tuple(
            SubscriptionUsageWindow(
                model_family=window.model_family,
                minutes=window.minutes,
                utilization=window.utilization,
                resets_at=window.resets_at,
            )
            for window in payload.windows
        ),
    )


@router.post(
    "/requests/{request_id}/conversation-title/eligibility",
    response_model=RoutingConversationTitleEligibilityResponseBody,
)
async def get_routing_conversation_title_eligibility(
    request_id: str,
    payload: RoutingConversationTitleEligibilityPayload,
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_db_session),
    service: RoutingConversationTitleService | None = Depends(
        get_routing_conversation_title_service
    ),
) -> RoutingConversationTitleEligibilityResponseBody:
    require_internal_token(settings, internal_token)
    if service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Routing log storage is not configured.",
        )
    generation = await service.eligible_generation(
        session,
        request_id=request_id,
        trigger=payload.trigger,
    )
    return RoutingConversationTitleEligibilityResponseBody(
        generation=generation,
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
    require_internal_token(settings, internal_token)
    if service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Routing log storage is not configured.",
        )
    updated = await service.record_title(
        session,
        request_id=request_id,
        title=payload.title,
    )
    return RoutingConversationTitleIngestResponseBody(updated=updated)


@router.post("/usage", response_model=RecordRoutingUsageResponseBody)
async def record_routing_usage(
    payload: RecordRoutingUsagePayload,
    session: AsyncSession = Depends(get_db_session),
    internal_token: str | None = Header(default=None, alias="X-Dari-Internal-Token"),
    settings: Settings = Depends(get_app_settings),
    recorder: RoutingUsageRecorder = Depends(get_routing_usage_recorder),
) -> RecordRoutingUsageResponseBody:
    """Bill one routed LLM call made with a Dari-managed provider key."""
    require_internal_token(settings, internal_token)
    return RecordRoutingUsageResponseBody(
        event_id=await recorder.record_llm_call(payload)
    )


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
