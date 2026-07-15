"""Organization credential routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    OrganizationAccessError,
    OrganizationCredentialOAuthService,
    OrganizationCredentialNotFoundError,
    OrganizationCredentialService,
    OrganizationNotFoundError,
    OrganizationPermissionError,
)
from agent_host.contracts import (
    CompleteSubscriptionOAuthPayload,
    CreateOrganizationCredentialPayload,
    CredentialScope,
    CreateOrganizationCredentialRequest,
    OrganizationCredentialResponseBody,
    OrganizationCredentialsResponseBody,
    StartSubscriptionOAuthPayload,
    StartSubscriptionOAuthResponseBody,
    UpsertOrganizationCredentialPayload,
    UpsertOrganizationCredentialRequest,
    UpsertOrganizationCredentialResponseBody,
)
from agent_host.execution import SubscriptionOAuthProviderError
from app.dependencies import (
    OrganizationRouteAuthContext,
    get_db_session,
    get_organization_credential_service,
    get_organization_credential_oauth_service,
    get_organization_route_auth_context,
)

router = APIRouter(
    prefix="/organizations/{organization_id}/credentials",
    tags=["credentials"],
)


@router.get("", response_model=OrganizationCredentialsResponseBody)
async def list_credentials(
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    credential_service: OrganizationCredentialService = Depends(
        get_organization_credential_service
    ),
) -> OrganizationCredentialsResponseBody:
    """List credentials for one accessible organization."""
    try:
        credentials = await credential_service.list_credentials(
            session,
            org.organization_id,
            user_id=org.user_id,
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


@router.post(
    "/oauth/sessions",
    response_model=StartSubscriptionOAuthResponseBody,
    status_code=status.HTTP_201_CREATED,
)
async def start_subscription_oauth(
    payload: StartSubscriptionOAuthPayload,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    oauth_service: OrganizationCredentialOAuthService = Depends(
        get_organization_credential_oauth_service
    ),
) -> StartSubscriptionOAuthResponseBody:
    """Start a user-owned provider subscription OAuth flow."""
    try:
        started = await oauth_service.start(
            session,
            org.organization_id,
            payload.provider,
            user_id=org.user_id,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SubscriptionOAuthProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return StartSubscriptionOAuthResponseBody.model_validate(
        started,
        from_attributes=True,
    )


@router.post(
    "/oauth/sessions/complete",
    response_model=OrganizationCredentialResponseBody,
)
async def complete_subscription_oauth(
    payload: CompleteSubscriptionOAuthPayload,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    oauth_service: OrganizationCredentialOAuthService = Depends(
        get_organization_credential_oauth_service
    ),
) -> OrganizationCredentialResponseBody:
    """Finish a provider subscription OAuth flow."""
    try:
        completed = await oauth_service.complete(
            session,
            org.organization_id,
            session_token=payload.session_token,
            authorization_response=payload.authorization_response,
            user_id=org.user_id,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SubscriptionOAuthProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return OrganizationCredentialResponseBody.model_validate(
        completed,
        from_attributes=True,
    )


@router.post(
    "",
    response_model=OrganizationCredentialResponseBody,
    status_code=status.HTTP_201_CREATED,
)
async def create_credential(
    payload: CreateOrganizationCredentialPayload,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    credential_service: OrganizationCredentialService = Depends(
        get_organization_credential_service
    ),
) -> OrganizationCredentialResponseBody:
    """Create one encrypted organization credential."""
    try:
        stored = await credential_service.create_credential(
            session,
            org.organization_id,
            CreateOrganizationCredentialRequest(
                name=payload.name,
                value=payload.value,
            ),
            user_id=org.user_id,
        )
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return OrganizationCredentialResponseBody.model_validate(
        stored,
        from_attributes=True,
    )


@router.put(
    "/{name}",
    response_model=UpsertOrganizationCredentialResponseBody,
)
async def upsert_credential(
    name: str,
    payload: UpsertOrganizationCredentialPayload,
    response: Response,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    credential_service: OrganizationCredentialService = Depends(
        get_organization_credential_service
    ),
) -> UpsertOrganizationCredentialResponseBody:
    """Create or update one encrypted organization credential."""
    try:
        stored = await credential_service.upsert_credential(
            session,
            org.organization_id,
            UpsertOrganizationCredentialRequest(name=name, value=payload.value),
            user_id=org.user_id,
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
    name: str,
    credential_scope: CredentialScope = Query(
        default="organization",
        alias="scope",
    ),
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    credential_service: OrganizationCredentialService = Depends(
        get_organization_credential_service
    ),
) -> OrganizationCredentialResponseBody:
    """Delete one organization credential."""
    try:
        deleted = await credential_service.delete_credential(
            session,
            org.organization_id,
            name,
            credential_scope=credential_scope,
            user_id=org.user_id,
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
