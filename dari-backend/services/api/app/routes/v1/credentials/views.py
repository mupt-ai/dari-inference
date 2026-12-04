"""Organization credential routes."""

from __future__ import annotations

import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    OrganizationAccessError,
    OrganizationCredentialNotFoundError,
    OrganizationCredentialService,
    OrganizationNotFoundError,
    OrganizationPermissionError,
    autorouting_allowed,
)
from agent_host.contracts import (
    ApiKeyProviderCredentialBody,
    AwsAssumeRoleProviderCredentialBody,
    AwsAssumeRoleTrustBody,
    AzureApiKeyProviderCredentialBody,
    CreateProviderCredentialPayload,
    CreateProviderCredentialRequest,
    CredentialAuthScheme,
    OrganizationCredentialResponseBody,
    OrganizationCredentialsResponseBody,
    ProviderCredentialBody,
    UpdateProviderCredentialPayload,
    UpdateProviderCredentialRequest,
)
from app.dependencies import (
    OrganizationRouteAuthContext,
    get_app_settings,
    get_db_session,
    get_organization_credential_service,
    get_organization_route_auth_context,
)
from app.settings import Settings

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
    settings: Settings = Depends(get_app_settings),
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
        ],
        autorouting_allowed=await autorouting_allowed(
            session, organization_id=org.organization_id
        ),
        aws_assume_role=_aws_assume_role_trust(settings, org.organization_id),
    )


@router.post(
    "/provider-credentials",
    response_model=OrganizationCredentialResponseBody,
    status_code=status.HTTP_201_CREATED,
)
async def create_provider_credential(
    payload: CreateProviderCredentialPayload,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    credential_service: OrganizationCredentialService = Depends(
        get_organization_credential_service
    ),
    settings: Settings = Depends(get_app_settings),
) -> OrganizationCredentialResponseBody:
    """Create one provider-typed encrypted credential."""
    _require_aws_assume_role_enabled(settings, payload.auth)
    auth_scheme, value = _provider_credential_material(
        payload.auth, organization_id=org.organization_id
    )
    try:
        stored = await credential_service.create_provider_credential(
            session,
            org.organization_id,
            CreateProviderCredentialRequest(
                label=payload.label,
                provider=payload.provider,
                auth_scheme=auth_scheme,
                value=value,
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
    "/provider-credentials/{credential_id}",
    response_model=OrganizationCredentialResponseBody,
)
async def update_provider_credential(
    credential_id: str,
    payload: UpdateProviderCredentialPayload,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    credential_service: OrganizationCredentialService = Depends(
        get_organization_credential_service
    ),
    settings: Settings = Depends(get_app_settings),
) -> OrganizationCredentialResponseBody:
    """Update one provider credential while preserving its stable ID."""
    _require_aws_assume_role_enabled(settings, payload.auth)
    auth_scheme, value = (
        _provider_credential_material(payload.auth, organization_id=org.organization_id)
        if payload.auth is not None
        else (None, None)
    )
    try:
        stored = await credential_service.update_provider_credential(
            session,
            org.organization_id,
            credential_id,
            UpdateProviderCredentialRequest(
                label=payload.label,
                auth_scheme=auth_scheme,
                value=value,
                region=payload.region,
                endpoint=payload.endpoint,
            ),
            user_id=org.user_id,
        )
    except (OrganizationCredentialNotFoundError, OrganizationNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return OrganizationCredentialResponseBody.model_validate(
        stored,
        from_attributes=True,
    )


@router.delete(
    "/provider-credentials/{credential_id}",
    response_model=OrganizationCredentialResponseBody,
)
async def delete_provider_credential(
    credential_id: str,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    credential_service: OrganizationCredentialService = Depends(
        get_organization_credential_service
    ),
) -> OrganizationCredentialResponseBody:
    """Delete one unreferenced provider credential by stable ID."""
    try:
        deleted = await credential_service.delete_provider_credential(
            session,
            org.organization_id,
            credential_id,
            user_id=org.user_id,
        )
    except (OrganizationCredentialNotFoundError, OrganizationNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return OrganizationCredentialResponseBody.model_validate(
        deleted,
        from_attributes=True,
    )


@router.delete(
    "/{name}",
    response_model=OrganizationCredentialResponseBody,
)
async def delete_credential(
    name: str,
    # Required so pre-removal clients that deleted organization secrets by
    # name get a validation error instead of disconnecting a subscription.
    credential_scope: Literal["user"] = Query(alias="scope"),
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    credential_service: OrganizationCredentialService = Depends(
        get_organization_credential_service
    ),
) -> OrganizationCredentialResponseBody:
    """Disconnect the caller's own subscription credential."""
    try:
        deleted = await credential_service.delete_user_credential(
            session,
            org.organization_id,
            name,
            user_id=org.user_id,
        )
    except OrganizationCredentialNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OrganizationAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return OrganizationCredentialResponseBody.model_validate(
        deleted,
        from_attributes=True,
    )


def _aws_assume_role_trust(
    settings: Settings, organization_id: str
) -> AwsAssumeRoleTrustBody | None:
    if not settings.aws_assume_role_principal_arn:
        return None
    return AwsAssumeRoleTrustBody(
        principal_arn=settings.aws_assume_role_principal_arn,
        # The organization ID is the External ID: unique per customer and not
        # customer-chosen, which is what the confused-deputy guard needs.
        external_id=organization_id,
    )


def _require_aws_assume_role_enabled(
    settings: Settings,
    auth: ProviderCredentialBody | None,
) -> None:
    if (
        isinstance(auth, AwsAssumeRoleProviderCredentialBody)
        and not settings.aws_assume_role_principal_arn
    ):
        raise HTTPException(
            status_code=400,
            detail="AWS AssumeRole credentials are not enabled on this Dari deployment.",
        )


def _provider_credential_material(
    auth: ProviderCredentialBody,
    *,
    organization_id: str,
) -> tuple[CredentialAuthScheme, str]:
    if isinstance(auth, ApiKeyProviderCredentialBody):
        return "api_key", auth.api_key.strip()
    if isinstance(auth, AzureApiKeyProviderCredentialBody):
        return (
            "azure_api_key",
            json.dumps(
                {
                    "type": "azure_api_key",
                    "api_key": auth.api_key.strip(),
                    "endpoint": auth.endpoint,
                },
                sort_keys=True,
                separators=(",", ":"),
            ),
        )
    if isinstance(auth, AwsAssumeRoleProviderCredentialBody):
        return (
            "aws_assume_role",
            json.dumps(
                {
                    "type": "aws_assume_role",
                    "role_arn": auth.role_arn.strip(),
                    "external_id": organization_id,
                    "region": auth.region.strip(),
                },
                sort_keys=True,
                separators=(",", ":"),
            ),
        )
    access_key_id = auth.access_key_id.strip()
    secret_access_key = auth.secret_access_key.strip()
    session_token = auth.session_token.strip() if auth.session_token else None
    region = auth.region.strip()
    return (
        "aws_sigv4",
        json.dumps(
            {
                "type": "aws_sigv4",
                "access_key_id": access_key_id,
                "secret_access_key": secret_access_key,
                **({"session_token": session_token} if session_token else {}),
                "region": region,
            },
            sort_keys=True,
            separators=(",", ":"),
        ),
    )
