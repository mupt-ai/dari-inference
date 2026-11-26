"""Organization credential routes."""

from __future__ import annotations

import json
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import (
    LocalSubscriptionReadOnlyError,
    OrganizationAccessError,
    OrganizationCredentialOAuthService,
    OrganizationCredentialNotFoundError,
    OrganizationCredentialService,
    OrganizationNotFoundError,
    OrganizationPermissionError,
    SubscriptionAccountConnectedError,
    autorouting_allowed,
)
from agent_host.contracts import (
    ApiKeyProviderCredentialBody,
    AwsAssumeRoleProviderCredentialBody,
    AwsAssumeRoleTrustBody,
    AzureApiKeyProviderCredentialBody,
    CompleteSubscriptionOAuthPayload,
    CreateProviderCredentialPayload,
    CreateProviderCredentialRequest,
    CredentialAuthScheme,
    LocalSubscriptionResponseBody,
    OrganizationCredentialResponseBody,
    OrganizationCredentialsResponseBody,
    ProviderCredentialBody,
    RenameSubscriptionPayload,
    SetSubscriptionAutoResetPayload,
    StartSubscriptionOAuthPayload,
    StartSubscriptionOAuthResponseBody,
    SubscriptionResetBody,
    SubscriptionResetsResponseBody,
    UpdateProviderCredentialPayload,
    UpdateProviderCredentialRequest,
    UseSubscriptionResetResponseBody,
)
from agent_host.execution import (
    SubscriptionOAuthProviderError,
    SubscriptionResets,
    SubscriptionUsageReader,
)
from app.dependencies import (
    OrganizationRouteAuthContext,
    get_app_settings,
    get_db_session,
    get_organization_credential_service,
    get_organization_credential_oauth_service,
    get_organization_route_auth_context,
    get_subscription_resets,
    get_subscription_usage_reader,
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
    usage_reader: SubscriptionUsageReader = Depends(get_subscription_usage_reader),
    settings: Settings = Depends(get_app_settings),
    refresh_usage: Annotated[
        bool,
        Query(
            description=(
                "Read the caller's ChatGPT, Claude Code, and OpenCode Go plan "
                "usage again when the last reading is stale."
            ),
        ),
    ] = False,
) -> OrganizationCredentialsResponseBody:
    """List credentials for one accessible organization."""
    try:
        if refresh_usage:
            await usage_reader.refresh_stale(user_id=org.user_id)
        credentials = await credential_service.list_credentials(
            session,
            org.organization_id,
            user_id=org.user_id,
        )
        local_subscriptions = await credential_service.list_local_subscriptions(
            session, org.organization_id, user_id=org.user_id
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
        local_subscriptions=[
            LocalSubscriptionResponseBody.model_validate(item, from_attributes=True)
            for item in local_subscriptions
        ],
        autorouting_allowed=await autorouting_allowed(
            session, organization_id=org.organization_id
        ),
        aws_assume_role=_aws_assume_role_trust(settings, org.organization_id),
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
            credential_name=payload.credential_name,
            moving_from=payload.moving_from,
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
    except (OrganizationNotFoundError, OrganizationCredentialNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except SubscriptionAccountConnectedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SubscriptionOAuthProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return OrganizationCredentialResponseBody.model_validate(
        completed,
        from_attributes=True,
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
        await credential_service.refuse_local_subscription(
            session, name, user_id=org.user_id
        )
        deleted = await credential_service.delete_user_credential(
            session,
            org.organization_id,
            name,
            user_id=org.user_id,
        )
    except LocalSubscriptionReadOnlyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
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


@router.put(
    "/{name}/label",
    response_model=OrganizationCredentialResponseBody,
)
async def rename_subscription(
    name: str,
    payload: RenameSubscriptionPayload,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    credential_service: OrganizationCredentialService = Depends(
        get_organization_credential_service
    ),
) -> OrganizationCredentialResponseBody:
    """Name one of the caller's subscriptions."""
    try:
        await credential_service.refuse_local_subscription(
            session, name, user_id=org.user_id
        )
        credential = await credential_service.rename_user_subscription(
            session,
            org.organization_id,
            name,
            user_id=org.user_id,
            label=payload.label,
        )
    except LocalSubscriptionReadOnlyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (OrganizationCredentialNotFoundError, OrganizationNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return OrganizationCredentialResponseBody.model_validate(
        credential,
        from_attributes=True,
    )


@router.put(
    "/{name}/auto-reset",
    response_model=OrganizationCredentialResponseBody,
)
async def set_subscription_auto_reset(
    name: str,
    payload: SetSubscriptionAutoResetPayload,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    credential_service: OrganizationCredentialService = Depends(
        get_organization_credential_service
    ),
) -> OrganizationCredentialResponseBody:
    """Let Dari spend the caller's ChatGPT or Claude Code subscription's banked resets."""
    try:
        await credential_service.refuse_local_subscription(
            session, name, user_id=org.user_id
        )
        credential = await credential_service.set_auto_redeem_resets(
            session,
            org.organization_id,
            name,
            user_id=org.user_id,
            enabled=payload.enabled,
        )
    except LocalSubscriptionReadOnlyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (OrganizationCredentialNotFoundError, OrganizationNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return OrganizationCredentialResponseBody.model_validate(
        credential,
        from_attributes=True,
    )


@router.post(
    "/{name}/mark-available",
    response_model=OrganizationCredentialResponseBody,
)
async def mark_credential_available(
    name: str,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    credential_service: OrganizationCredentialService = Depends(
        get_organization_credential_service
    ),
) -> OrganizationCredentialResponseBody:
    """Clear a usage-limit hold on the caller's own subscription credential."""
    try:
        await credential_service.refuse_local_subscription(
            session, name, user_id=org.user_id
        )
        credential = await credential_service.mark_credential_available(
            session,
            org.organization_id,
            name,
            user_id=org.user_id,
        )
    except LocalSubscriptionReadOnlyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except OrganizationCredentialNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except OrganizationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return OrganizationCredentialResponseBody.model_validate(
        credential,
        from_attributes=True,
    )


@router.get(
    "/{name}/resets",
    response_model=SubscriptionResetsResponseBody,
)
async def list_subscription_resets(
    name: str,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    credential_service: OrganizationCredentialService = Depends(
        get_organization_credential_service
    ),
    resets: SubscriptionResets = Depends(get_subscription_resets),
) -> SubscriptionResetsResponseBody:
    """The banked resets the caller's ChatGPT or Claude Code subscription has left."""
    try:
        await credential_service.refuse_local_subscription(
            session, name, user_id=org.user_id
        )
        record = await credential_service.resettable_subscription(
            session, org.organization_id, name, user_id=org.user_id
        )
        listed, read_at = await resets.list(session, record)
    except LocalSubscriptionReadOnlyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (OrganizationCredentialNotFoundError, OrganizationNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (RuntimeError, SubscriptionOAuthProviderError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return SubscriptionResetsResponseBody(
        resets=[SubscriptionResetBody.model_validate(reset) for reset in listed],
        read_at=read_at,
    )


@router.post(
    "/{name}/resets/{reset_id}/use",
    response_model=UseSubscriptionResetResponseBody,
)
async def use_subscription_reset(
    name: str,
    reset_id: str,
    session: AsyncSession = Depends(get_db_session),
    org: OrganizationRouteAuthContext = Depends(get_organization_route_auth_context),
    credential_service: OrganizationCredentialService = Depends(
        get_organization_credential_service
    ),
    resets: SubscriptionResets = Depends(get_subscription_resets),
) -> UseSubscriptionResetResponseBody:
    """Spend one of the caller's banked resets now."""
    try:
        await credential_service.refuse_local_subscription(
            session, name, user_id=org.user_id
        )
        record = await credential_service.resettable_subscription(
            session, org.organization_id, name, user_id=org.user_id
        )
        result = await resets.use(session, record, reset_id)
    except LocalSubscriptionReadOnlyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (OrganizationCredentialNotFoundError, OrganizationNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OrganizationAccessError, OrganizationPermissionError) as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (RuntimeError, SubscriptionOAuthProviderError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return UseSubscriptionResetResponseBody(result=result)
