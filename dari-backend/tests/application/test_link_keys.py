from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from agent_host.application import OrganizationCredentialService, OrganizationService
from agent_host.application.link import (
    LinkGrantError,
    disable_link_app,
    rotate_link_app_secret,
)
from agent_host.application.routing import ModelRouterService
from agent_host.application.routing_model_catalog.loader import (
    built_in_router_model_offerings,
)
from agent_host.contracts import BootstrapUserRequest, SubscriptionOAuthProvider
from agent_host.application.credentials import (
    _provider_credential_name,
    _value_fingerprint,
)
from agent_host.domain import generate_prefixed_id
from agent_host.db import LinkApp, LinkGrant, OrganizationCredential, metadata
from agent_host.execution import (
    InsecureTestCredentialCipher,
    OrganizationCredentialResolver,
)
from credential_test_support import StaticProviderKeyChecker
from link_test_support import app as link_app, grant as link_grant
from test_link import (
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
        cipher=cipher, key_checker=StaticProviderKeyChecker(frozenset())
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


async def _key(world, provider: str, api_key: str) -> OrganizationCredential:
    """One of the user's own provider API keys, as the routing service saves it."""
    session, user_id = world["session"], world["user_id"]
    cipher = world["credentials"]._cipher
    now = datetime.now(tz=UTC)
    credential_id = generate_prefixed_id("cred")
    record = OrganizationCredential(
        id=credential_id,
        organization_id=None,
        owner_user_id=user_id,
        scope="user",
        name=_provider_credential_name(provider, credential_id),
        label=f"Key ending {api_key[-4:]}",
        provider=provider,
        auth_scheme="api_key",
        safe_metadata={},
        payload_version=1,
        migration_key=None,
        credential_kind="secret",
        oauth_provider=None,
        ciphertext=await cipher.encrypt(api_key),
        kms_key_name=cipher.key_name,
        value_fingerprint=_value_fingerprint(api_key),
        created_by_user_id=user_id,
        updated_by_user_id=user_id,
        created_at=now,
        updated_at=now,
        last_used_at=None,
        deleted_at=None,
    )
    session.add(record)
    await session.commit()
    return record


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
    openai_key = await _key(world, "openai", "sk-openai-user")
    anthropic_key = await _key(world, "anthropic", "sk-ant-user")
    openrouter_key = await _key(world, "openrouter", "sk-or-user1234")
    assert openrouter_key.label == "Key ending 1234"
    app = await link_app(session, organization_id=world["organization_id"])

    async def resolve(grant_id: str):
        return await routers.resolve_link_router(
            session, router_id="default", grant_id=grant_id
        )

    grant_id = await link_grant(
        session,
        user_id=user_id,
        client_id=app.id,
        credential_ids=[codex, openai_key.id, anthropic_key.id],
    )

    # The Codex plan serves OpenAI first, then the OpenAI key in the same
    # request; the Anthropic key serves Claude to any client, and the
    # router's own keys serve nothing. The grant does not save history, so
    # its requests are ZDR.
    resolved = await resolve(grant_id)
    assert resolved is not None
    assert resolved.provider_credentials["openai/gpt-5.6-sol"]["apiKey"] == "codex"
    (fallback,) = resolved.model_fallbacks["openai/gpt-5.6-sol"]
    assert fallback.subscription is None and fallback.config.provider == "openai"
    assert resolved.provider_keys == {
        "anthropic": "sk-ant-user",
        "openai": "sk-openai-user",
    }
    assert resolved.provider_key_sources["anthropic"] == "user"
    # The key serving a provider, whose monthly spend its requests count.
    assert resolved.link_key_credential_ids == {
        "anthropic": anthropic_key.id,
        "openai": openai_key.id,
    }
    assert {"anthropic/claude-opus-5", "openai/gpt-5.6-sol"} <= set(
        resolved.enabled_models
    )
    assert resolved.link_models is not None
    assert "anthropic/claude-haiku-5-5" in resolved.link_models
    assert resolved.zdr is True

    # With the Codex plan at its limit, the OpenAI key serves.
    held = await session.get(OrganizationCredential, codex)
    held.unavailable_until = datetime.now(tz=UTC) + timedelta(hours=1)
    await session.commit()
    resolved = await resolve(grant_id)
    assert "openai/gpt-5.6-sol" not in resolved.provider_credentials
    assert resolved.provider_keys["openai"] == "sk-openai-user"

    # A gateway key serves the catalog models its gateway maps, through it.
    gateway_grant = await link_grant(
        session, user_id=user_id, client_id=app.id, credential_ids=[openrouter_key.id]
    )
    resolved = await resolve(gateway_grant)
    assert set(resolved.link_models) == {
        entry.id
        for entry in built_in_router_model_offerings()
        if entry.provider == "openrouter"
    }
    assert {config.provider for config in resolved.model_configs.values()} == {
        "openrouter"
    }
    assert resolved.provider_keys == {"openrouter": "sk-or-user1234"}


@pytest.mark.asyncio
async def test_an_opencode_go_plan_serves_the_other_makers_models_it_runs(
    world,
) -> None:
    session, routers = world["session"], world["routers"]
    user_id = world["user_id"]
    go = await _connect(
        session,
        world["cipher"],
        organization_id=world["organization_id"],
        user_id=user_id,
        provider=SubscriptionOAuthProvider.OPENCODE_GO,
        access_token="go-plan",
    )
    app = await link_app(session, organization_id=world["organization_id"])

    async def resolve(*credential_ids: str):
        return await routers.resolve_link_router(
            session,
            router_id="default",
            grant_id=await link_grant(
                session,
                user_id=user_id,
                client_id=app.id,
                credential_ids=list(credential_ids),
            ),
        )

    # OpenCode Go has no models of its own: each one it runs is another
    # maker's, whose own provider is Fireworks.
    go_models = {
        entry.id
        for entry in built_in_router_model_offerings()
        if entry.provider == "opencode-go"
    }
    kimi = "moonshotai/Kimi-K3"
    assert kimi in go_models

    # A grant of the plan alone serves exactly those models, on the plan,
    # with no key behind it.
    alone = await resolve(go)
    assert set(alone.link_models) == go_models
    assert {config.provider for config in alone.model_configs.values()} == {
        "opencode-go"
    }
    assert alone.provider_credentials[kimi]["apiKey"] == "go-plan"
    assert alone.provider_keys == {}
    assert alone.model_fallbacks == {}

    # With a key for the models' own provider, the plan still serves first
    # and the key takes over in the same request.
    fireworks = await _key(world, "fireworks", "sk-fw-user")
    keyed = await resolve(go, fireworks.id)
    assert go_models <= set(keyed.link_models)
    assert keyed.model_configs[kimi].provider == "opencode-go"
    assert keyed.provider_credentials[kimi]["apiKey"] == "go-plan"
    (fallback,) = keyed.model_fallbacks[kimi]
    assert fallback.subscription is None and fallback.config.provider == "fireworks"
    assert keyed.provider_keys == {"fireworks": "sk-fw-user"}

    # Beside a gateway key alone, the plan serves first and the gateway key
    # takes over.
    openrouter = await _key(world, "openrouter", "sk-or-user1234")
    with_gateway = await resolve(go, openrouter.id)
    assert with_gateway.model_configs[kimi].provider == "opencode-go"
    (fallback,) = with_gateway.model_fallbacks[kimi]
    assert fallback.subscription is None and fallback.config.provider == "openrouter"


@pytest.mark.asyncio
async def test_a_disabled_app_ends_its_grants_and_a_rotated_secret_replaces_the_old(
    world,
) -> None:
    session = world["session"]
    organization_id = world["organization_id"]
    key = await _key(world, "openai", "sk-openai-user")
    app = await link_app(
        session,
        organization_id=organization_id,
        user_id=world["user_id"],
        name="Bench",
        client_secret_hash="a" * 64,
    )
    grant_id = await link_grant(
        session, user_id=world["user_id"], client_id=app.id, credential_ids=[key.id]
    )

    # Only the organization's own confidential apps rotate, to a secret the
    # gateway made.
    class _Secrets:
        async def new_client_secret(self) -> tuple[str, str]:
            return "dlk_cs_new", "b" * 64

    async def rotate(organization: str, client_id: str) -> str | None:
        return await rotate_link_app_secret(
            session,
            apps=_Secrets(),  # type: ignore[arg-type]
            organization_id=organization,
            client_id=client_id,
        )

    assert await rotate("org_other", app.id) is None
    public = await link_app(
        session, organization_id=organization_id, user_id=world["user_id"]
    )
    with pytest.raises(LinkGrantError, match="public app"):
        await rotate(organization_id, public.id)
    assert await rotate(organization_id, app.id) == "dlk_cs_new"
    record = await session.get(LinkApp, app.id)
    assert record is not None
    assert record.client_secret_hash == "b" * 64

    # Disabling ends every grant, and the gateway finds no app to serve.
    assert not await disable_link_app(
        session, organization_id="org_other", client_id=app.id
    )
    assert await disable_link_app(
        session, organization_id=organization_id, client_id=app.id
    )
    await session.refresh(record)
    assert record.disabled_at is not None
    ended = await session.get(LinkGrant, grant_id)
    assert ended is not None and ended.revoked_at is not None
