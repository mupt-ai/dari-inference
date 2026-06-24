"""Organization storage binding routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    OrganizationAccessError,
    OrganizationNotFoundError,
    OrganizationPermissionError,
    StorageBindingNotFoundError,
    StorageBindingService,
    StorageBindingValidationError,
)
from agent_host.contracts import (
    CreateStorageBindingPayload,
    CreateStorageBindingRequest,
    StorageBindingResponseBody,
    StorageBindingsResponseBody,
)
from app.dependencies import (
    OrganizationRouteAuthContext,
    get_db_session,
    get_organization_route_auth_context,
    get_storage_binding_service,
)

router = APIRouter(
    prefix="/organizations/{organization_id}/storage-bindings",
    tags=["storage-bindings"],
)


@router.get("", response_model=StorageBindingsResponseBody)
async def list_storage_bindings(
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    storage_binding_service: StorageBindingService = Depends(
        get_storage_binding_service
    ),
) -> StorageBindingsResponseBody:
    """List storage bindings for one accessible organization."""
    try:
        storage_bindings = await storage_binding_service.list_storage_bindings(
            session,
            org.organization_id,
            user_id=org.user_id,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return StorageBindingsResponseBody(
        storage_bindings=[
            StorageBindingResponseBody.model_validate(item, from_attributes=True)
            for item in storage_bindings
        ]
    )


@router.post(
    "",
    response_model=StorageBindingResponseBody,
    status_code=status.HTTP_201_CREATED,
)
async def create_storage_binding(
    payload: CreateStorageBindingPayload,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    storage_binding_service: StorageBindingService = Depends(
        get_storage_binding_service
    ),
) -> StorageBindingResponseBody:
    """Create one organization storage binding."""
    try:
        created = await storage_binding_service.create_storage_binding(
            session,
            org.organization_id,
            CreateStorageBindingRequest(
                provider=payload.provider,
                name=payload.name,
                bucket=payload.bucket,
                base_prefix=payload.base_prefix,
                service_account_key_credential_name=(
                    payload.service_account_key_credential_name
                ),
            ),
            user_id=org.user_id,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except StorageBindingValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return StorageBindingResponseBody.model_validate(created, from_attributes=True)


@router.get(
    "/{storage_binding_id}",
    response_model=StorageBindingResponseBody,
)
async def get_storage_binding(
    storage_binding_id: str,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    storage_binding_service: StorageBindingService = Depends(
        get_storage_binding_service
    ),
) -> StorageBindingResponseBody:
    """Get one organization storage binding."""
    try:
        storage_binding = await storage_binding_service.get_storage_binding(
            session,
            org.organization_id,
            storage_binding_id,
            user_id=org.user_id,
        )
    except (OrganizationNotFoundError, StorageBindingNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return StorageBindingResponseBody.model_validate(
        storage_binding,
        from_attributes=True,
    )


@router.delete(
    "/{storage_binding_id}",
    response_model=StorageBindingResponseBody,
)
async def delete_storage_binding(
    storage_binding_id: str,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    storage_binding_service: StorageBindingService = Depends(
        get_storage_binding_service
    ),
) -> StorageBindingResponseBody:
    """Delete one organization storage binding."""
    try:
        deleted = await storage_binding_service.delete_storage_binding(
            session,
            org.organization_id,
            storage_binding_id,
            user_id=org.user_id,
        )
    except (OrganizationNotFoundError, StorageBindingNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return StorageBindingResponseBody.model_validate(deleted, from_attributes=True)
