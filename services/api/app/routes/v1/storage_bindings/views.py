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
    get_current_user_id,
    get_db_session,
    get_storage_binding_service,
)

router = APIRouter(
    prefix="/organizations/{organization_id}/storage-bindings",
    tags=["storage-bindings"],
)


@router.get("", response_model=StorageBindingsResponseBody)
async def list_storage_bindings(
    organization_id: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    storage_binding_service: StorageBindingService = Depends(
        get_storage_binding_service
    ),
) -> StorageBindingsResponseBody:
    """List storage bindings for one accessible organization."""
    try:
        storage_bindings = await storage_binding_service.list_storage_bindings(
            session,
            organization_id,
            user_id=user_id,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return StorageBindingsResponseBody(
        storage_bindings=[_build_response(item) for item in storage_bindings]
    )


@router.post(
    "",
    response_model=StorageBindingResponseBody,
    status_code=status.HTTP_201_CREATED,
)
async def create_storage_binding(
    organization_id: str,
    payload: CreateStorageBindingPayload,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    storage_binding_service: StorageBindingService = Depends(
        get_storage_binding_service
    ),
) -> StorageBindingResponseBody:
    """Create one organization storage binding."""
    try:
        created = await storage_binding_service.create_storage_binding(
            session,
            organization_id,
            CreateStorageBindingRequest(
                provider=payload.provider,
                bucket=payload.bucket,
                base_prefix=payload.base_prefix,
                target_environment=payload.target_environment,
                service_account_key_credential_name=(
                    payload.service_account_key_credential_name
                ),
            ),
            user_id=user_id,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except StorageBindingValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _build_response(created)


@router.get(
    "/{storage_binding_id}",
    response_model=StorageBindingResponseBody,
)
async def get_storage_binding(
    organization_id: str,
    storage_binding_id: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    storage_binding_service: StorageBindingService = Depends(
        get_storage_binding_service
    ),
) -> StorageBindingResponseBody:
    """Get one organization storage binding."""
    try:
        storage_binding = await storage_binding_service.get_storage_binding(
            session,
            organization_id,
            storage_binding_id,
            user_id=user_id,
        )
    except (OrganizationNotFoundError, StorageBindingNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return _build_response(storage_binding)


@router.delete(
    "/{storage_binding_id}",
    response_model=StorageBindingResponseBody,
)
async def delete_storage_binding(
    organization_id: str,
    storage_binding_id: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    storage_binding_service: StorageBindingService = Depends(
        get_storage_binding_service
    ),
) -> StorageBindingResponseBody:
    """Delete one organization storage binding."""
    try:
        deleted = await storage_binding_service.delete_storage_binding(
            session,
            organization_id,
            storage_binding_id,
            user_id=user_id,
        )
    except (OrganizationNotFoundError, StorageBindingNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return _build_response(deleted)


def _build_response(storage_binding) -> StorageBindingResponseBody:
    return StorageBindingResponseBody(
        id=storage_binding.id,
        provider=storage_binding.provider,
        bucket=storage_binding.bucket,
        base_prefix=storage_binding.base_prefix,
        target_environment=storage_binding.target_environment,
        service_account_key_credential_name=(
            storage_binding.service_account_key_credential_name
        ),
        created_by_user_id=storage_binding.created_by_user_id,
        updated_by_user_id=storage_binding.updated_by_user_id,
        created_at=storage_binding.created_at,
        updated_at=storage_binding.updated_at,
        deleted_at=storage_binding.deleted_at,
    )
