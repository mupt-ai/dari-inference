"""Routing API key management routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies import (
    get_current_routing_user_id,
    get_db_session,
    get_routing_api_key_service,
)
from app.schemas.api_keys import (
    CreateRoutingApiKeyPayload,
    IssuedRoutingApiKeyResponseBody,
    RoutingApiKeyResponseBody,
    RoutingApiKeysResponseBody,
)
from app.services.routing_keys import IssuedRoutingApiKey, RoutingApiKeyService

router = APIRouter(tags=["api-keys"])


@router.get("/api-keys", response_model=RoutingApiKeysResponseBody)
async def list_api_keys(
    user_id: str = Depends(get_current_routing_user_id),
    session: AsyncSession = Depends(get_db_session),
    key_service: RoutingApiKeyService = Depends(get_routing_api_key_service),
) -> RoutingApiKeysResponseBody:
    """List routing API keys for the signed-in user."""
    api_keys = await key_service.list_api_keys(session, user_id)
    return RoutingApiKeysResponseBody(
        api_keys=[
            RoutingApiKeyResponseBody.model_validate(item, from_attributes=True)
            for item in api_keys
        ]
    )


@router.post(
    "/api-keys",
    response_model=IssuedRoutingApiKeyResponseBody,
    status_code=status.HTTP_201_CREATED,
)
async def create_api_key(
    payload: CreateRoutingApiKeyPayload,
    user_id: str = Depends(get_current_routing_user_id),
    session: AsyncSession = Depends(get_db_session),
    key_service: RoutingApiKeyService = Depends(get_routing_api_key_service),
) -> IssuedRoutingApiKeyResponseBody:
    """Create a routing API key and return the plaintext secret once."""
    try:
        issued = await key_service.create_api_key(
            session,
            user_id,
            label=payload.label,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _build_issued_response(issued)


@router.delete(
    "/api-keys/{api_key_id}",
    response_model=RoutingApiKeyResponseBody,
)
async def revoke_api_key(
    api_key_id: str,
    user_id: str = Depends(get_current_routing_user_id),
    session: AsyncSession = Depends(get_db_session),
    key_service: RoutingApiKeyService = Depends(get_routing_api_key_service),
) -> RoutingApiKeyResponseBody:
    """Revoke one routing API key owned by the signed-in user."""
    revoked = await key_service.revoke_api_key(session, user_id, api_key_id)
    if revoked is None:
        raise HTTPException(status_code=404, detail="API key not found.")
    return RoutingApiKeyResponseBody.model_validate(revoked, from_attributes=True)


def _build_issued_response(
    issued: IssuedRoutingApiKey,
) -> IssuedRoutingApiKeyResponseBody:
    metadata = RoutingApiKeyResponseBody.model_validate(
        issued.metadata,
        from_attributes=True,
    )
    return IssuedRoutingApiKeyResponseBody(
        **metadata.model_dump(),
        api_key=issued.api_key,
    )
