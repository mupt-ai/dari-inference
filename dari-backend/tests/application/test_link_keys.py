from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from agent_host.application import OrganizationCredentialService, OrganizationService
from agent_host.application.link import (
    LinkGrantError,
    LinkTokenRejectedError,
    approve_link_grant,
    authenticate_link_token,
    disable_link_app,
    exchange_link_code,
    link_grant_for_access_token,
    list_link_grants,
    refresh_link_grant,
    register_link_app,
    remove_link_plan,
    rotate_link_app_secret,
)
from agent_host.application.routing import ModelRouterService
from agent_host.application.routing_model_catalog.loader import (
    built_in_router_model_offerings,
)
from agent_host.contracts import BootstrapUserRequest, SubscriptionOAuthProvider
from agent_host.db import OrganizationCredential, metadata
from agent_host.execution import (
    InsecureTestCredentialCipher,
    OrganizationCredentialResolver,
)
from credential_test_support import StaticProviderKeyChecker
from test_link import (
    CHALLENGE,
    REDIRECT_URI,
    _connect,
    _NoInvitations,
    _NoManagedKeys,
    _NoOAuthRefresh,
)


@pytest.fixture
async def world():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    cipher = InsecureTestCredentialCipher()
    organizations = OrganizationService(invitation_email_sender=_NoInvitations())
    routers = ModelRouterService(
        cipher=cipher,
        organization_service=organizations,
        managed_key_resolver=_NoManagedKeys(),
        organization_credential_resolver=OrganizationCredentialResolver(
            cipher=cipher, oauth_client=_NoOAuthRefresh()
        ),
    )
    credentials = OrganizationCredentialService(
        cipher=cipher, key_checker=StaticProviderKeyChecker(frozenset({"sk-revoked"}))
    )
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            boot = await organizations.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_keys",
                    email="keys@example.test",
                    display_name="Keys",
                ),
            )
            router = await routers.create_router(
                session,
                boot.organizations[0].id,
                user_id=boot.user_id,
                name="Linked",
                enabled_models=["anthropic/claude-opus-5", "openai/gpt-5.6-terra"],
                provider_keys={
                    "anthropic": "sk-ant-router",
                    "openai": "sk-openai-router",
                },
            )
            await routers.set_default_router(
                session, boot.organizations[0].id, router.id, user_id=boot.user_id
            )
            yield {
                "session": session,
                "cipher": cipher,
                "routers": routers,
                "credentials": credentials,
                "organization_id": boot.organizations[0].id,
                "user_id": boot.user_id,
            }
    finally:
        await engine.dispose()


async def _grant(world, app_id: str, credential_ids: list[str], **options) -> str:
    session = world["session"]
    code = await approve_link_grant(
        session,
        user_id=world["user_id"],
        organization_id=world["organization_id"],
        client_id=app_id,
        redirect_uri=REDIRECT_URI,
        code_challenge=CHALLENGE,
        credential_ids=credential_ids,
        **options,
    )
    tokens = await exchange_link_code(
        session,
        client_id=app_id,
        code=code,
        redirect_uri=REDIRECT_URI,
        code_challenge=CHALLENGE,
    )
    return tokens.access_token


@pytest.mark.asyncio
async def test_granted_api_keys_serve_their_providers_after_subscriptions(
    world,
) -> None:
    session, routers = world["session"], world["routers"]
    user_id = world["user_id"]
    codex = await _connect(
        session,
        world["cipher"],
        organization_id=world["organization_id"],
        user_id=user_id,
        provider=SubscriptionOAuthProvider.OPENAI_CODEX,
        access_token="codex",
    )
    add_key = world["credentials"].add_user_api_key
    # A key the provider refuses is not saved.
    with pytest.raises(ValueError, match="rejected"):
        await add_key(session, user_id=user_id, provider="openai", api_key="sk-revoked")
    openai_key = await add_key(
        session, user_id=user_id, provider="openai", api_key="sk-openai-user"
    )
    anthropic_key = await add_key(
        session, user_id=user_id, provider="anthropic", api_key="sk-ant-user"
    )
    openrouter_key = await add_key(
        session, user_id=user_id, provider="openrouter", api_key="sk-or-user1234"
    )
    assert openrouter_key.label == "Key ending 1234"
    app, _ = await register_link_app(
        session,
        organization_id=world["organization_id"],
        user_id=user_id,
        name="Notes",
        redirect_uris=[REDIRECT_URI],
    )

    # A key of a provider the app did not ask for is refused.
    with pytest.raises(LinkGrantError, match="cannot use"):
        await _grant(
            world,
            app.id,
            [openrouter_key.id],
            plans=["api_key"],
            key_providers=["anthropic"],
        )
    access_token = await _grant(
        world,
        app.id,
        [codex, openai_key.id, anthropic_key.id],
        plans=["openai_codex", "api_key"],
        key_providers=["openai", "anthropic"],
    )

    # The Codex plan serves OpenAI first; the Anthropic key serves Claude to
    # any client, and the router's own keys serve nothing. The grant does not
    # save history, so its requests are ZDR.
    resolved = await routers.resolve_router(
        session, router_id="default", plaintext_api_key=access_token
    )
    assert resolved is not None
    assert resolved.provider_keys["openai"] == "codex"
    assert resolved.provider_keys["anthropic"] == "sk-ant-user"
    assert resolved.provider_key_sources["anthropic"] == "user"
    assert resolved.enabled_models == (
        "anthropic/claude-opus-5",
        "openai/gpt-5.6-terra",
    )
    assert resolved.link_models is not None
    assert "anthropic/claude-haiku-5-5" in resolved.link_models
    assert resolved.zdr is True
    _, _, plans = await link_grant_for_access_token(session, access_token)
    assert {plan.id for plan in plans} == {codex, openai_key.id, anthropic_key.id}

    # With the Codex plan at its limit, the OpenAI key serves.
    held = await session.get(OrganizationCredential, codex)
    held.unavailable_until = datetime.now(tz=UTC) + timedelta(hours=1)
    await session.commit()
    resolved = await routers.resolve_router(
        session, router_id="default", plaintext_api_key=access_token
    )
    assert resolved.provider_keys["openai"] == "sk-openai-user"

    # A gateway key serves the catalog models its gateway maps, through it.
    gateway_token = await _grant(world, app.id, [openrouter_key.id], save_history=True)
    resolved = await routers.resolve_router(
        session, router_id="default", plaintext_api_key=gateway_token
    )
    assert set(resolved.link_models) == {
        entry.id
        for entry in built_in_router_model_offerings()
        if entry.provider == "openrouter"
    }
    assert {config.provider for config in resolved.model_configs.values()} == {
        "openrouter"
    }
    assert resolved.provider_keys == {"openrouter": "sk-or-user1234"}
    assert resolved.zdr is False

    # Removing a plan takes it from every grant; a grant left empty ends.
    assert await remove_link_plan(
        session, user_id=user_id, credential_id=openrouter_key.id
    )
    assert not await remove_link_plan(
        session, user_id=user_id, credential_id=openrouter_key.id
    )
    with pytest.raises(LinkTokenRejectedError):
        await authenticate_link_token(session, gateway_token)
    assert await remove_link_plan(
        session, user_id=user_id, credential_id=anthropic_key.id
    )
    [(grant, _)] = await list_link_grants(session, user_id=user_id)
    assert sorted(grant.credential_ids) == sorted([codex, openai_key.id])


@pytest.mark.asyncio
async def test_a_disabled_app_is_refused_and_a_rotated_secret_replaces_the_old(
    world,
) -> None:
    session = world["session"]
    organization_id = world["organization_id"]
    key = await world["credentials"].add_user_api_key(
        session, user_id=world["user_id"], provider="openai", api_key="sk-openai-user"
    )
    app, secret = await register_link_app(
        session,
        organization_id=organization_id,
        user_id=world["user_id"],
        name="Bench",
        redirect_uris=[REDIRECT_URI],
        confidential=True,
    )
    code = await approve_link_grant(
        session,
        user_id=world["user_id"],
        organization_id=organization_id,
        client_id=app.id,
        redirect_uri=REDIRECT_URI,
        code_challenge=CHALLENGE,
        credential_ids=[key.id],
    )
    tokens = await exchange_link_code(
        session,
        client_id=app.id,
        client_secret=secret,
        code=code,
        redirect_uri=REDIRECT_URI,
        code_challenge=CHALLENGE,
    )

    # Only the organization's own confidential apps rotate.
    assert (
        await rotate_link_app_secret(
            session, organization_id="org_other", client_id=app.id
        )
        is None
    )
    public, _ = await register_link_app(
        session,
        organization_id=organization_id,
        user_id=world["user_id"],
        name="Notes",
        redirect_uris=[REDIRECT_URI],
    )
    with pytest.raises(LinkGrantError, match="public app"):
        await rotate_link_app_secret(
            session, organization_id=organization_id, client_id=public.id
        )
    rotated = await rotate_link_app_secret(
        session, organization_id=organization_id, client_id=app.id
    )
    assert rotated is not None and rotated != secret
    with pytest.raises(LinkGrantError) as old:
        await refresh_link_grant(
            session,
            client_id=app.id,
            client_secret=secret,
            refresh_token=tokens.refresh_token,
        )
    assert old.value.code == "invalid_client"
    await refresh_link_grant(
        session,
        client_id=app.id,
        client_secret=rotated,
        refresh_token=tokens.refresh_token,
    )

    # Disabling ends every grant and refuses the app consent and tokens.
    assert not await disable_link_app(
        session, organization_id="org_other", client_id=app.id
    )
    assert await disable_link_app(
        session, organization_id=organization_id, client_id=app.id
    )
    with pytest.raises(LinkTokenRejectedError) as revoked:
        await authenticate_link_token(session, tokens.access_token)
    assert revoked.value.code == "grant_revoked"
    with pytest.raises(LinkGrantError) as refresh:
        await refresh_link_grant(
            session,
            client_id=app.id,
            client_secret=rotated,
            refresh_token=tokens.refresh_token,
        )
    assert refresh.value.code == "invalid_client"
    with pytest.raises(LinkGrantError) as consent:
        await approve_link_grant(
            session,
            user_id=world["user_id"],
            organization_id=organization_id,
            client_id=app.id,
            redirect_uri=REDIRECT_URI,
            code_challenge=CHALLENGE,
            credential_ids=[key.id],
        )
    assert consent.value.code == "invalid_client"
