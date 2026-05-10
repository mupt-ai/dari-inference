"""Organization credential routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    OrganizationAccessError,
    OrganizationCredentialNotFoundError,
    OrganizationCredentialService,
    OrganizationNotFoundError,
    OrganizationPermissionError,
)
from agent_host.contracts import (
    OrganizationCredentialResponseBody,
    OrganizationCredentialsResponseBody,
    UpsertOrganizationCredentialPayload,
    UpsertOrganizationCredentialRequest,
    UpsertOrganizationCredentialResponseBody,
)
from app.dependencies import (
    get_current_user_id,
    get_db_session,
    get_organization_credential_service,
)

router = APIRouter(
    prefix="/organizations/{organization_id}/credentials",
    tags=["credentials"],
)


@router.get("", response_model=OrganizationCredentialsResponseBody)
async def list_credentials(
    organization_id: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    credential_service: OrganizationCredentialService = Depends(
        get_organization_credential_service
    ),
) -> OrganizationCredentialsResponseBody:
    """List credentials for one accessible organization."""
    try:
        credentials = await credential_service.list_credentials(
            session,
            organization_id,
            user_id=user_id,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return OrganizationCredentialsResponseBody(
        credentials=[
            OrganizationCredentialResponseBody.model_validate(
                item,
                from_attributes=True,
            )
            for item in credentials
        ]
    )


@router.put(
    "/{name}",
    response_model=UpsertOrganizationCredentialResponseBody,
)
async def upsert_credential(
    organization_id: str,
    name: str,
    payload: UpsertOrganizationCredentialPayload,
    response: Response,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    credential_service: OrganizationCredentialService = Depends(
        get_organization_credential_service
    ),
) -> UpsertOrganizationCredentialResponseBody:
    """Create or update one encrypted organization credential."""
    try:
        stored = await credential_service.upsert_credential(
            session,
            organization_id,
            UpsertOrganizationCredentialRequest(name=name, value=payload.value),
            user_id=user_id,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    response.status_code = (
        status.HTTP_201_CREATED if stored.created else status.HTTP_200_OK
    )
    return UpsertOrganizationCredentialResponseBody(
        **OrganizationCredentialResponseBody.model_validate(
            stored.credential,
            from_attributes=True,
        ).model_dump(),
        created=stored.created,
    )


@router.delete(
    "/{name}",
    response_model=OrganizationCredentialResponseBody,
)
async def delete_credential(
    organization_id: str,
    name: str,
    session: AsyncSession = Depends(get_db_session),
    user_id: str = Depends(get_current_user_id),
    credential_service: OrganizationCredentialService = Depends(
        get_organization_credential_service
    ),
) -> OrganizationCredentialResponseBody:
    """Delete one organization credential."""
    try:
        deleted = await credential_service.delete_credential(
            session,
            organization_id,
            name,
            user_id=user_id,
        )
    except OrganizationCredentialNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return OrganizationCredentialResponseBody.model_validate(
        deleted,
        from_attributes=True,
    )
