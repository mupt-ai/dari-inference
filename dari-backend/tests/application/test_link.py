from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from agent_host.application import (
    OrganizationCredentialService,
    OrganizationService,
    PersonalSubscriptionUnavailableError,
    serialize_subscription_oauth_credential,
)
from agent_host.application.errors import LinkGrantUnavailableError
from agent_host.application.link import (
    end_link_grant,
    link_grant_has_available_subscription,
    list_link_grants,
    live_link_grant,
)
from agent_host.application.routing import ModelRouterService
from agent_host.contracts import (
    BootstrapUserRequest,
    SubscriptionOAuthCredential,
    SubscriptionOAuthProvider,
)
from agent_host.db import LinkGrant, OrganizationCredential, metadata
from agent_host.execution import (
    InsecureTestCredentialCipher,
    OrganizationCredentialResolver,
)
from credential_test_support import StaticProviderKeyChecker
from link_test_support import app as link_app, grant as link_grant


class _NoOAuthRefresh:
    async def refresh(
        self, credential: SubscriptionOAuthCredential
    ) -> SubscriptionOAuthCredential:
        raise AssertionError("these subscriptions should not need a refresh")


class _NoInvitations:
    async def send_organization_invitation(self, invitation: object) -> None:
        raise AssertionError("these tests send no invitations")


class _NoManagedKeys:
    def managed_key_for(self, name: str) -> str | None:
        return f"managed-{name}"


async def _connect(
    session: AsyncSession,
    cipher: InsecureTestCredentialCipher,
    *,
    organization_id: str,
    user_id: str,
    provider: SubscriptionOAuthProvider,
    access_token: str,
) -> str:
    credential = SubscriptionOAuthCredential(
        provider=provider,
        access_token=access_token,
        refresh_token=f"{access_token}-refresh",
        expires_at=datetime.now(tz=UTC) + timedelta(hours=1),
    )
    stored = await OrganizationCredentialService(
        cipher=cipher, key_checker=StaticProviderKeyChecker()
    ).upsert_oauth_credential(
        session,
        organization_id,
        name=f"{provider.value.upper()}_OAUTH_TOKEN",
        credential=credential,
        encrypted_value=await cipher.encrypt(
            serialize_subscription_oauth_credential(credential)
        ),
        user_id=user_id,
    )
    return stored.credential.id


@pytest.mark.asyncio
async def test_a_link_grant_routes_only_on_its_subscriptions() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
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
    try:
        async with factory() as session:
            boot = await organizations.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_link",
                    email="link@example.test",
                    display_name="Link",
                ),
            )
            organization_id = boot.organizations[0].id
            user_id = boot.user_id
            # The router has its own keys and serves no subscription itself.
            router = await routers.create_router(
                session,
                organization_id,
                user_id=user_id,
                name="Linked",
                enabled_models=["anthropic/claude-opus-5", "openai/gpt-5.6-terra"],
                provider_keys={
                    "anthropic": "sk-ant-router",
                    "openai": "sk-openai-router",
                },
            )
            await routers.set_default_router(
                session, organization_id, router.id, user_id=user_id
            )
            connect = {
                "cipher": cipher,
                "organization_id": organization_id,
                "user_id": user_id,
            }
            await _connect(
                session,
                provider=SubscriptionOAuthProvider.OPENAI_CODEX,
                access_token="codex-a",
                **connect,
            )
            codex_b = await _connect(
                session,
                provider=SubscriptionOAuthProvider.OPENAI_CODEX,
                access_token="codex-b",
                **connect,
            )
            await _connect(
                session,
                provider=SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE,
                access_token="claude",
                **connect,
            )
            app = await link_app(
                session, organization_id=organization_id, user_id=user_id
            )
            grant_id = await link_grant(
                session, user_id=user_id, client_id=app.id, credential_ids=[codex_b]
            )
            [(grant, _)] = await list_link_grants(session, user_id=user_id)
            # The grant routes in the user's personal organization.
            assert grant.id == grant_id
            assert grant.organization_id == organization_id
            assert grant.save_history is False

            # Claude Code could be served by the Claude subscription or the
            # router's key, but the grant names only the second Codex plan.
            resolved = await routers.resolve_link_router(
                session,
                router_id="default",
                grant_id=grant_id,
                client_harness="claude_code",
            )
            assert resolved is not None
            # A grant runs apart from any router: `dari/routing` chooses among
            # every catalog model of its plan's provider, and none of another
            # provider's.
            assert resolved.router_id == grant_id
            assert resolved.link_models is not None
            assert resolved.enabled_models == resolved.link_models
            assert "openai/gpt-5.6-sol" in resolved.link_models
            assert all(model.startswith("openai/") for model in resolved.link_models)
            assert set(resolved.model_configs) == set(resolved.link_models)
            assert (resolved.link_unserved, resolved.link_held) == ([], {})
            assert resolved.provider_keys == {}
            assert resolved.provider_credentials["openai/gpt-5.6-sol"] == {
                "apiKey": "codex-b",
                "subscription": "openai_codex",
                "credentialId": codex_b,
            }
            assert resolved.model_fallbacks == {}
            assert resolved.link_grant_id == grant.id
            assert resolved.attributed_user_id == user_id
            assert resolved.api_key_id is None
            # The user's own requests still start on their first Codex plan.
            assert (
                await session.get(OrganizationCredential, codex_b)
            ).subscription_activated_at is None

            retry_args = dict(
                user_id=user_id,
                oauth_provider=SubscriptionOAuthProvider.OPENAI_CODEX,
                model="openai/gpt-5.6-terra",
                link_grant_id=grant_id,
            )
            retry = await routers.next_subscription(session, **retry_args)
            assert retry is not None and retry.credential_id == codex_b
            assert (
                await routers.next_subscription(
                    session, **{**retry_args, "user_id": "another-user"}
                )
                is None
            )

            # Named routers are not open to grants.
            assert (
                await routers.resolve_link_router(
                    session, router_id=router.id, grant_id=grant_id
                )
                is None
            )

            # The granted plan is exhausted: the first Codex plan and the
            # router's keys could serve, but nothing falls back.
            held = await session.get(OrganizationCredential, codex_b)
            held.unavailable_until = datetime.now(tz=UTC) + timedelta(hours=1)
            await session.commit()
            # Failover is judged among the grant's plans: the user's other
            # Codex plan does not count.
            assert not await link_grant_has_available_subscription(
                session,
                grant_id=grant.id,
                provider=SubscriptionOAuthProvider.OPENAI_CODEX,
            )
            with pytest.raises(LinkGrantUnavailableError) as exhausted:
                await routers.resolve_link_router(
                    session,
                    router_id="default",
                    grant_id=grant_id,
                    client_harness="claude_code",
                )
            # What it found goes to the gateway, which words why.
            assert exhausted.value.code == "link_grant_unserved"
            assert exhausted.value.link["link_unserved"] == ["openai"]
            assert all(
                plan["unavailable_until"] is not None
                for plan in exhausted.value.link["link_granted"]
            )
            assert await routers.next_subscription(session, **retry_args) is None
            assert isinstance(exhausted.value, PersonalSubscriptionUnavailableError)

            # A revoked grant resolves nothing.
            assert await end_link_grant(
                session,
                grant_id=grant_id,
                by="reuse_detected",
                now=datetime.now(tz=UTC),
            )
            assert (
                await routers.resolve_link_router(
                    session, router_id="default", grant_id=grant_id
                )
                is None
            )
            assert await list_link_grants(session, user_id=user_id) == []
            assert await routers.next_subscription(session, **retry_args) is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_claude_grant_tells_a_plain_client_why_and_apps_end_grants() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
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
    try:
        async with factory() as session:
            boot = await organizations.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_claude_link",
                    email="claude-link@example.test",
                    display_name="Claude Link",
                ),
            )
            organization_id = boot.organizations[0].id
            user_id = boot.user_id
            router = await routers.create_router(
                session,
                organization_id,
                user_id=user_id,
                name="Linked",
                enabled_models=["anthropic/claude-opus-5", "openai/gpt-5.6-terra"],
                provider_keys={
                    "anthropic": "sk-ant-router",
                    "openai": "sk-openai-router",
                },
            )
            await routers.set_default_router(
                session, organization_id, router.id, user_id=user_id
            )
            claude = await _connect(
                session,
                cipher,
                organization_id=organization_id,
                user_id=user_id,
                provider=SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE,
                access_token="claude",
            )
            # An open registration (RFC 7591) has no owner.
            app = await link_app(session, name="Open App")
            grant_id = await link_grant(
                session, user_id=user_id, client_id=app.id, credential_ids=[claude]
            )

            # A Claude Code plan serves only Claude Code itself.
            with pytest.raises(LinkGrantUnavailableError) as mismatch:
                await routers.resolve_link_router(
                    session, router_id="default", grant_id=grant_id
                )
            assert mismatch.value.link["link_unserved"] == ["anthropic"]
            assert mismatch.value.link["link_granted"] == [
                {"kind": "anthropic_claude_code", "unavailable_until": None}
            ]
            resolved = await routers.resolve_link_router(
                session,
                router_id="default",
                grant_id=grant_id,
                client_harness="claude_code",
            )
            assert resolved is not None
            assert "anthropic/claude-opus-5" in resolved.enabled_models
            assert all(
                model.startswith("anthropic/") for model in resolved.enabled_models
            )
            # No role's model replaces the one a grant's request names.
            assert resolved.role_models.main is None

            # The app ends the grant: it is no longer live.
            assert await end_link_grant(
                session, grant_id=grant_id, by="app", now=datetime.now(tz=UTC)
            )
            assert await live_link_grant(session, grant_id) is None
            assert (await session.get(LinkGrant, grant_id)).revoked_by == "app"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_child_token_serves_only_its_models() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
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
    try:
        async with factory() as session:
            boot = await organizations.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_server_link",
                    email="server-link@example.test",
                    display_name="Server Link",
                ),
            )
            organization_id = boot.organizations[0].id
            user_id = boot.user_id
            router = await routers.create_router(
                session,
                organization_id,
                user_id=user_id,
                name="Linked",
                enabled_models=["anthropic/claude-opus-5"],
                provider_keys={"anthropic": "sk-ant-router"},
            )
            await routers.set_default_router(
                session, organization_id, router.id, user_id=user_id
            )
            connect = {
                "cipher": cipher,
                "organization_id": organization_id,
                "user_id": user_id,
            }
            codex = await _connect(
                session,
                provider=SubscriptionOAuthProvider.OPENAI_CODEX,
                access_token="codex",
                **connect,
            )
            claude = await _connect(
                session,
                provider=SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE,
                access_token="claude",
                **connect,
            )
            app = await link_app(
                session, organization_id=organization_id, user_id=user_id
            )
            grant_id = await link_grant(
                session,
                user_id=user_id,
                client_id=app.id,
                credential_ids=[codex, claude],
            )

            # Whatever the organization's router lists, a plain client is
            # served every OpenAI catalog model; a Claude model is refused
            # with the reason.
            plain = await routers.resolve_link_router(
                session, router_id="default", grant_id=grant_id
            )
            assert plain is not None
            assert plain.enabled_models == plain.link_models
            assert "openai/gpt-5.6-sol" in (plain.link_models or ())
            assert plain.link_unserved == ["anthropic"]

            pinned = await routers.resolve_link_router(
                session,
                router_id="default",
                grant_id=grant_id,
                pins=[("openai/gpt-5.6-sol", "high")],
                tags={"run": "r1", "trial": "7"},
            )
            assert pinned is not None
            assert pinned.enabled_models == ("openai/gpt-5.6-sol",)
            assert pinned.link_models == ("openai/gpt-5.6-sol",)
            assert pinned.link_pins == [
                {"model": "openai/gpt-5.6-sol", "thinking": "high"}
            ]
            assert pinned.link_tags == {"run": "r1", "trial": "7"}
            assert (
                pinned.provider_credentials["openai/gpt-5.6-sol"]["apiKey"] == "codex"
            )

            # A child token pinned to a model its plan cannot serve this
            # client is refused with the reason.
            with pytest.raises(LinkGrantUnavailableError) as mismatch:
                await routers.resolve_link_router(
                    session,
                    router_id="default",
                    grant_id=grant_id,
                    pins=[("anthropic/claude-opus-5", None)],
                )
            assert mismatch.value.link["link_unserved"] == ["anthropic"]
    finally:
        await engine.dispose()
