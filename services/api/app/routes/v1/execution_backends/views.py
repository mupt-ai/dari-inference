"""Organization execution backend routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    ExecutionBackendNotFoundError,
    ExecutionBackendPlatformError,
    ExecutionBackendService,
    ExecutionBackendValidationError,
    OrganizationAccessError,
    OrganizationNotFoundError,
    OrganizationPermissionError,
)
from agent_host.contracts import (
    CreateExecutionBackendPayload,
    CreateExecutionBackendRequest,
    E2BExecutionBackendConfig,
    E2BExecutionBackendConfigPayload,
    ExecutionBackendResponseBody,
    ExecutionBackendsResponseBody,
)
from agent_host.domain import ExecutionBackendProvider
from app.dependencies import (
    get_current_user_id,
    get_db_session,
    get_execution_backend_service,
)

router = APIRouter(
    prefix="/organizations/{organization_id}/execution-backends",
    tags=["execution-backends"],
)


@router.get("", response_model=ExecutionBackendsResponseBody)
async def list_execution_backends(
    organization_id: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    execution_backend_service: ExecutionBackendService = Depends(
        get_execution_backend_service
    ),
) -> ExecutionBackendsResponseBody:
    """List execution backends for one accessible organization."""
    try:
        execution_backends = await execution_backend_service.list_execution_backends(
            session,
            organization_id,
            user_id=user_id,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return ExecutionBackendsResponseBody(
        execution_backends=[_build_response(item) for item in execution_backends]
    )


@router.post(
    "",
    response_model=ExecutionBackendResponseBody,
    status_code=status.HTTP_201_CREATED,
)
async def create_execution_backend(
    organization_id: str,
    payload: CreateExecutionBackendPayload,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    execution_backend_service: ExecutionBackendService = Depends(
        get_execution_backend_service
    ),
) -> ExecutionBackendResponseBody:
    """Create one immutable encrypted execution backend."""
    try:
        created = await execution_backend_service.create_execution_backend(
            session,
            organization_id,
            _build_create_request(payload),
            user_id=user_id,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ExecutionBackendPlatformError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except (ExecutionBackendValidationError, ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _build_response(created)


@router.get(
    "/{execution_backend_id}",
    response_model=ExecutionBackendResponseBody,
)
async def get_execution_backend(
    organization_id: str,
    execution_backend_id: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    execution_backend_service: ExecutionBackendService = Depends(
        get_execution_backend_service
    ),
) -> ExecutionBackendResponseBody:
    """Get one execution backend."""
    try:
        execution_backend = await execution_backend_service.get_execution_backend(
            session,
            organization_id,
            execution_backend_id,
            user_id=user_id,
        )
    except (ExecutionBackendNotFoundError, OrganizationNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return _build_response(execution_backend)


@router.delete(
    "/{execution_backend_id}",
    response_model=ExecutionBackendResponseBody,
)
async def delete_execution_backend(
    organization_id: str,
    execution_backend_id: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    execution_backend_service: ExecutionBackendService = Depends(
        get_execution_backend_service
    ),
) -> ExecutionBackendResponseBody:
    """Delete one execution backend."""
    try:
        deleted = await execution_backend_service.delete_execution_backend(
            session,
            organization_id,
            execution_backend_id,
            user_id=user_id,
        )
    except (ExecutionBackendNotFoundError, OrganizationNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return _build_response(deleted)


def _build_create_request(
    payload: CreateExecutionBackendPayload,
) -> CreateExecutionBackendRequest:
    if payload.provider is ExecutionBackendProvider.E2B:
        if "api_key" in payload.config:
            raise ExecutionBackendValidationError(
                "Execution backend inline config.api_key is no longer supported; "
                "use config.api_key_credential_name."
            )
        try:
            config_payload = E2BExecutionBackendConfigPayload.model_validate(
                payload.config
            )
        except ValidationError as exc:
            raise ExecutionBackendValidationError(
                _format_config_payload_error(exc)
            ) from exc

        config = E2BExecutionBackendConfig.from_stored_object(
            config_payload.model_dump()
        )
        return CreateExecutionBackendRequest(
            name=payload.name,
            provider=payload.provider,
            config=config,
        )
    raise ExecutionBackendValidationError(
        f"Execution backend provider {payload.provider.value!r} is not supported yet."
    )


def _format_config_payload_error(exc: ValidationError) -> str:
    extra_fields = sorted(
        repr(str(error["loc"][-1]))
        for error in exc.errors()
        if error.get("type") == "extra_forbidden" and error.get("loc")
    )
    if extra_fields:
        return (
            "Execution backend config contains unsupported fields: "
            + ", ".join(extra_fields)
            + "."
        )

    missing_api_key_credential_name = any(
        error.get("type") == "missing"
        and tuple(error.get("loc", ())) == ("api_key_credential_name",)
        for error in exc.errors()
    )
    if missing_api_key_credential_name:
        return "Execution backend config is missing string api_key_credential_name."

    return str(exc)


def _build_response(execution_backend) -> ExecutionBackendResponseBody:
    return ExecutionBackendResponseBody(
        id=execution_backend.id,
        name=execution_backend.name,
        provider=execution_backend.provider,
        status=execution_backend.status,
        status_reason=execution_backend.status_reason,
        created_by_user_id=execution_backend.created_by_user_id,
        updated_by_user_id=execution_backend.updated_by_user_id,
        created_at=execution_backend.created_at,
        updated_at=execution_backend.updated_at,
        last_validated_at=execution_backend.last_validated_at,
        last_used_at=execution_backend.last_used_at,
        deleted_at=execution_backend.deleted_at,
    )
