"""Organization router routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import StreamingResponse

from agent_host.application import (
    ROUTER_REQUESTS_DEFAULT_LIMIT,
    ROUTER_REQUESTS_MAX_LIMIT,
    RouterModelCatalogEntry,
    RouterModelCost,
    OrganizationAccessError,
    OrganizationNotFoundError,
    OrganizationPermissionError,
    ModelRouterService,
    ModelRouterSummary,
    OrganizationCredentialNotFoundError,
    RouterRequestSummary,
    RouterClientKeyConflictError,
)
from agent_host.contracts import (
    CodingAgent,
    CreateCustomRouterModelPayload,
    CreateRouterPayload,
    RouterModelCatalogResponseBody,
    RouterModelResponseBody,
    RouterModelSuggestionResponseBody,
    RouterModelSuggestionsResponseBody,
    RouterRequestResponseBody,
    RouterRequestsResponseBody,
    RouterResponseBody,
    RoutersResponseBody,
    UpdateRouterPayload,
)
from app.dependencies import (
    OrganizationRouteAuthContext,
    get_db_session,
    get_model_router_service,
    get_organization_route_auth_context,
)

router = APIRouter(prefix="/organizations/{organization_id}/routers", tags=["routing"])


@router.get("", response_model=RoutersResponseBody)
async def list_routers(
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: ModelRouterService = Depends(get_model_router_service),
) -> RoutersResponseBody:
    try:
        routers = await service.list_routers(
            session,
            org.organization_id,
            user_id=org.user_id,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return RoutersResponseBody(
        routers=[_router_response_body(item) for item in routers]
    )


@router.post("", response_model=RouterResponseBody)
async def create_router(
    payload: CreateRouterPayload,
    response: Response,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: ModelRouterService = Depends(get_model_router_service),
) -> RouterResponseBody:
    try:
        created = await service.create_router(
            session,
            org.organization_id,
            user_id=org.user_id,
            name=payload.name,
            enabled_models=payload.enabled_models,
            provider_keys=payload.provider_keys,
            client_key=payload.client_key,
            coding_agent=payload.coding_agent,
            provider_credential_ids=payload.provider_credential_ids,
            provider_auth={
                provider: auth.model_dump()
                for provider, auth in payload.provider_auth.items()
            },
            provider_key_sources=payload.provider_key_sources,
            model_providers=payload.model_providers,
            routing_strategy=payload.routing_strategy,
            custom_config=(
                payload.custom_config.model_dump()
                if payload.custom_config is not None
                else None
            ),
            role_models=(
                payload.role_models.model_dump()
                if payload.role_models is not None
                else None
            ),
            role_prompts=(
                payload.role_prompts.model_dump()
                if payload.role_prompts is not None
                else None
            ),
            model_thinking_levels=payload.model_thinking_levels,
            model_output_token_overrides=payload.model_output_token_overrides,
            fast_models=payload.fast_models,
            speculative_routing=payload.speculative_routing,
            session_pinning=payload.session_pinning,
            native_compaction=payload.native_compaction,
            primary_retries=payload.primary_retries,
            subscription_providers=payload.subscription_providers,
            subscription_api_fallback_models=payload.subscription_api_fallback_models,
            subscription_models=payload.subscription_models,
            personal_oauth_enabled=payload.personal_oauth_enabled,
            personal_oauth_fallback_enabled=payload.personal_oauth_fallback_enabled,
            eval_score_imputation=payload.eval_score_imputation,
            image_capability_filtering=payload.image_capability_filtering,
            allow_long_context=payload.allow_long_context,
            lease_context_enabled=payload.lease_context_enabled,
            selector_image_input_enabled=payload.selector_image_input_enabled,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OrganizationCredentialNotFoundError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except RouterClientKeyConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    response.status_code = status.HTTP_201_CREATED
    return _router_response_body(created)


@router.get("/model-catalog", response_model=RouterModelCatalogResponseBody)
async def list_router_model_catalog(
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: ModelRouterService = Depends(get_model_router_service),
    include_deprecated: bool = Query(False, description="Include deprecated models."),
) -> RouterModelCatalogResponseBody:
    try:
        groups = await service.list_model_catalog(
            session,
            org.organization_id,
            user_id=org.user_id,
            include_deprecated=include_deprecated,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return RouterModelCatalogResponseBody.from_groups(groups)


@router.get("/model-suggestions", response_model=RouterModelSuggestionsResponseBody)
async def list_router_model_suggestions(
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: ModelRouterService = Depends(get_model_router_service),
) -> RouterModelSuggestionsResponseBody:
    try:
        suggestions = await service.list_model_suggestions(
            session,
            org.organization_id,
            user_id=org.user_id,
        )
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return RouterModelSuggestionsResponseBody(
        suggestions=[
            RouterModelSuggestionResponseBody(
                id=suggestion.id,
                label=suggestion.label,
                description=suggestion.description,
                model_ids=list(suggestion.models),
                models={
                    model_id: list(levels)
                    for model_id, levels in suggestion.models.items()
                },
            )
            for suggestion in suggestions.suggestions
        ]
    )


@router.post("/model-catalog/custom", response_model=RouterModelResponseBody)
async def upsert_custom_router_model(
    payload: CreateCustomRouterModelPayload,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: ModelRouterService = Depends(get_model_router_service),
) -> RouterModelResponseBody:
    try:
        group = await service.upsert_custom_model(
            session,
            org.organization_id,
            user_id=org.user_id,
            model=RouterModelCatalogEntry(
                id=payload.id,
                provider=payload.provider,
                provider_label=payload.provider_label,
                display_name=payload.display_name,
                native_model_id=payload.native_model_id,
                base_url=payload.base_url,
                credential_id=payload.credential_id,
                api="openai-completions",
                context_window=payload.context_window,
                supported_thinking_levels=(
                    tuple(payload.supported_thinking_levels)
                    if payload.supported_thinking_levels is not None
                    else None
                ),
                supports_managed_key=False,
                cost=RouterModelCost(
                    input=payload.cost.input,
                    output=payload.cost.output,
                    cached_input=payload.cost.cached_input,
                    cache_write=payload.cost.cache_write,
                    cached_input_set="cached_input" in payload.cost.model_fields_set,
                    cache_write_set="cache_write" in payload.cost.model_fields_set,
                ),
            ),
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return RouterModelResponseBody.model_validate(group.models[0], from_attributes=True)


@router.delete(
    "/model-catalog/custom/{model_id:path}", status_code=status.HTTP_204_NO_CONTENT
)
async def delete_custom_router_model(
    model_id: str,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: ModelRouterService = Depends(get_model_router_service),
) -> Response:
    try:
        await service.delete_custom_model(
            session,
            org.organization_id,
            model_id,
            user_id=org.user_id,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{router_id}", response_model=RouterResponseBody)
async def get_router(
    router_id: str,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: ModelRouterService = Depends(get_model_router_service),
) -> RouterResponseBody:
    try:
        found = await service.get_router(
            session,
            org.organization_id,
            router_id,
            user_id=org.user_id,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return _router_response_body(found)


@router.get("/{router_id}/requests", response_model=RouterRequestsResponseBody)
async def list_router_requests(
    router_id: str,
    limit: int = Query(
        default=ROUTER_REQUESTS_DEFAULT_LIMIT, ge=1, le=ROUTER_REQUESTS_MAX_LIMIT
    ),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: ModelRouterService = Depends(get_model_router_service),
) -> RouterRequestsResponseBody:
    try:
        page = await service.list_router_requests(
            session,
            org.organization_id,
            router_id,
            user_id=org.user_id,
            limit=limit,
            offset=offset,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return RouterRequestsResponseBody(
        requests=[
            _router_request_body(
                item, organization_id=org.organization_id, router_id=router_id
            )
            for item in page.requests
        ],
        limit=page.limit,
        offset=page.offset,
        next_offset=page.next_offset,
    )


def _router_request_body(
    item: RouterRequestSummary, *, organization_id: str, router_id: str
) -> RouterRequestResponseBody:
    body = RouterRequestResponseBody.model_validate(item, from_attributes=True)
    request_base = (
        f"/v1/organizations/{organization_id}/routers/{router_id}/requests/{item.id}"
    )
    urls: dict[str, str] = {}
    if item.stored_content.client_request:
        urls["client_request_url"] = f"{request_base}/client-request"
    if item.stored_content.selector_output:
        urls["selector_output_url"] = f"{request_base}/selector-output"
    return body.model_copy(update=urls) if urls else body


@router.get("/{router_id}/requests/{request_id}/selector-output")
async def get_router_request_selector_output(
    router_id: str,
    request_id: str,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: ModelRouterService = Depends(get_model_router_service),
) -> StreamingResponse:
    try:
        payload = await service.get_router_request_selector_output(
            session,
            org.organization_id,
            router_id,
            request_id,
            user_id=org.user_id,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return StreamingResponse(
        payload.chunks,
        media_type=payload.content_type,
        # Selector output can paraphrase user content; keep it out of caches.
        headers={"Cache-Control": "no-store"},
    )


@router.get("/{router_id}/requests/{request_id}/client-request")
async def get_router_request_client_payload(
    router_id: str,
    request_id: str,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: ModelRouterService = Depends(get_model_router_service),
) -> StreamingResponse:
    try:
        payload = await service.get_router_request_client_payload(
            session,
            org.organization_id,
            router_id,
            request_id,
            user_id=org.user_id,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return StreamingResponse(
        payload.chunks,
        media_type=payload.content_type,
        # The payload contains stored user prompts; keep it out of caches.
        headers={
            "Cache-Control": "no-store",
            **(
                {"X-Dari-Request-Format": payload.request_format}
                if payload.request_format is not None
                else {}
            ),
        },
    )


@router.put("/{router_id}", response_model=RouterResponseBody)
async def update_router(
    router_id: str,
    payload: UpdateRouterPayload,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: ModelRouterService = Depends(get_model_router_service),
) -> RouterResponseBody:
    try:
        updated = await service.update_router(
            session,
            org.organization_id,
            router_id,
            user_id=org.user_id,
            name=payload.name,
            enabled_models=payload.enabled_models,
            provider_keys=payload.provider_keys,
            provider_credential_ids=payload.provider_credential_ids,
            provider_auth={
                provider: auth.model_dump()
                for provider, auth in payload.provider_auth.items()
            },
            provider_key_sources=payload.provider_key_sources,
            model_providers=payload.model_providers,
            routing_strategy=payload.routing_strategy,
            custom_config=(
                payload.custom_config.model_dump()
                if payload.custom_config is not None
                else None
            ),
            role_models=(
                payload.role_models.model_dump()
                if payload.role_models is not None
                else None
            ),
            role_prompts=(
                payload.role_prompts.model_dump()
                if payload.role_prompts is not None
                else None
            ),
            model_thinking_levels=payload.model_thinking_levels,
            model_output_token_overrides=payload.model_output_token_overrides,
            fast_models=payload.fast_models,
            speculative_routing=payload.speculative_routing,
            session_pinning=payload.session_pinning,
            native_compaction=payload.native_compaction,
            primary_retries=payload.primary_retries,
            subscription_providers=payload.subscription_providers,
            subscription_api_fallback_models=payload.subscription_api_fallback_models,
            subscription_models=payload.subscription_models,
            personal_oauth_enabled=payload.personal_oauth_enabled,
            personal_oauth_fallback_enabled=payload.personal_oauth_fallback_enabled,
            eval_score_imputation=payload.eval_score_imputation,
            image_capability_filtering=payload.image_capability_filtering,
            allow_long_context=payload.allow_long_context,
            lease_context_enabled=payload.lease_context_enabled,
            selector_image_input_enabled=payload.selector_image_input_enabled,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OrganizationCredentialNotFoundError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _router_response_body(updated)


@router.post("/{router_id}/set-default", response_model=RouterResponseBody)
async def set_default_router(
    router_id: str,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: ModelRouterService = Depends(get_model_router_service),
) -> RouterResponseBody:
    try:
        updated = await service.set_default_router(
            session,
            org.organization_id,
            router_id,
            user_id=org.user_id,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return _router_response_body(updated)


@router.put(
    "/{router_id}/coding-agents/{coding_agent}", response_model=RouterResponseBody
)
async def assign_coding_agent(
    router_id: str,
    coding_agent: CodingAgent,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: ModelRouterService = Depends(get_model_router_service),
) -> RouterResponseBody:
    try:
        updated = await service.assign_coding_agent(
            session,
            org.organization_id,
            router_id,
            coding_agent,
            user_id=org.user_id,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return _router_response_body(updated)


@router.delete("/{router_id}", response_model=RouterResponseBody)
async def delete_router(
    router_id: str,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    service: ModelRouterService = Depends(get_model_router_service),
) -> RouterResponseBody:
    try:
        deleted = await service.delete_router(
            session,
            org.organization_id,
            router_id,
            user_id=org.user_id,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _router_response_body(deleted)


def _router_response_body(item: ModelRouterSummary) -> RouterResponseBody:
    return RouterResponseBody.model_validate(
        {
            "id": item.id,
            "name": item.name,
            "client_key": item.client_key,
            "is_default": item.is_default,
            "coding_agents": list(item.coding_agents),
            "enabled_models": list(item.enabled_models),
            "model_providers": item.model_providers,
            "providers": list(item.providers),
            "provider_key_sources": item.provider_key_sources,
            "provider_credential_ids": item.provider_credential_ids,
            "provider_auth": item.provider_auth,
            "zdr": item.zdr,
            "routing_strategy": item.routing_strategy,
            "custom_config": (
                item.custom_config.to_json() if item.custom_config is not None else None
            ),
            "role_models": item.role_models.to_json(),
            "role_prompts": item.role_prompts.to_json(),
            "model_thinking_levels": item.model_thinking_levels,
            "model_output_token_overrides": item.model_output_token_overrides,
            "fast_models": list(item.fast_models),
            "speculative_routing": item.speculative_routing,
            "session_pinning": item.session_pinning,
            "native_compaction": item.native_compaction,
            "primary_retries": item.primary_retries,
            "subscription_providers": list(item.subscription_providers),
            "subscription_api_fallback_models": list(
                item.subscription_api_fallback_models
            ),
            "subscription_models": list(item.subscription_models),
            # Deprecated: released CLIs read these router-wide switches.
            "personal_oauth_enabled": bool(item.subscription_providers),
            "personal_oauth_fallback_enabled": bool(
                item.subscription_api_fallback_models
            ),
            "eval_score_imputation": item.eval_score_imputation,
            "image_capability_filtering": item.image_capability_filtering,
            "allow_long_context": item.allow_long_context,
            "lease_context_enabled": item.lease_context_enabled,
            "selector_image_input_enabled": item.selector_image_input_enabled,
            "created_by_user_id": item.created_by_user_id,
            "created_at": item.created_at,
            "updated_at": item.updated_at,
            "deleted_at": item.deleted_at,
        }
    )
