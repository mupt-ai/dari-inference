from __future__ import annotations

from datetime import UTC, datetime, timedelta
import hashlib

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
    LinkGrantError,
    LinkTokenRejectedError,
    approve_link_grant,
    authenticate_link_token,
    exchange_link_code,
    exchange_link_token,
    link_grant_for_access_token,
    link_grant_has_available_subscription,
    list_link_grants,
    refresh_link_grant,
    register_link_app,
    revoke_link_grant,
    revoke_link_token,
)
from agent_host.application.routing import ModelRouterService
from agent_host.contracts import (
    BootstrapUserRequest,
    SubscriptionOAuthCredential,
    SubscriptionOAuthProvider,
)
from agent_host.db import LinkToken, OrganizationCredential, metadata
from agent_host.execution import (
    InsecureTestCredentialCipher,
    OrganizationCredentialResolver,
)
from credential_test_support import StaticProviderKeyChecker

REDIRECT_URI = "https://notes.example/callback"
CHALLENGE = "c" * 43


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
            app, client_secret = await register_link_app(
                session,
                organization_id=organization_id,
                user_id=user_id,
                name="Notes",
                redirect_uris=[REDIRECT_URI],
            )
            assert client_secret is None

            # Only the user's own subscriptions can be granted.
            with pytest.raises(LinkGrantError) as foreign:
                await approve_link_grant(
                    session,
                    user_id=user_id,
                    organization_id=organization_id,
                    client_id=app.id,
                    redirect_uri=REDIRECT_URI,
                    code_challenge=CHALLENGE,
                    credential_ids=["cred_someone_else"],
                )
            assert foreign.value.code == "invalid_request"

            code = await approve_link_grant(
                session,
                user_id=user_id,
                organization_id=organization_id,
                client_id=app.id,
                redirect_uri=REDIRECT_URI,
                code_challenge=CHALLENGE,
                credential_ids=[codex_b],
            )
            with pytest.raises(LinkGrantError):
                await exchange_link_code(
                    session,
                    client_id=app.id,
                    code=code,
                    redirect_uri=REDIRECT_URI,
                    code_challenge="d" * 43,
                )
            tokens = await exchange_link_code(
                session,
                client_id=app.id,
                code=code,
                redirect_uri=REDIRECT_URI,
                code_challenge=CHALLENGE,
            )
            assert tokens.expires_in == 3600
            # Codes are single-use.
            with pytest.raises(LinkGrantError):
                await exchange_link_code(
                    session,
                    client_id=app.id,
                    code=code,
                    redirect_uri=REDIRECT_URI,
                    code_challenge=CHALLENGE,
                )
            [(grant, _)] = await list_link_grants(session, user_id=user_id)

            # Claude Code could be served by the Claude subscription or the
            # router's key, but the grant names only the second Codex plan.
            resolved = await routers.resolve_router(
                session,
                router_id="default",
                plaintext_api_key=tokens.access_token,
                client_harness="claude_code",
            )
            assert resolved is not None
            # `dari/routing` chooses among the router's own models the grant
            # serves; the grant may also name any other catalog model of its
            # plan's provider, and none of another provider's.
            assert resolved.enabled_models == ("openai/gpt-5.6-terra",)
            assert resolved.link_models is not None
            assert resolved.link_models[0] == "openai/gpt-5.6-terra"
            assert "openai/gpt-5.6-sol" in resolved.link_models
            assert all(model.startswith("openai/") for model in resolved.link_models)
            assert set(resolved.model_configs) == set(resolved.link_models)
            assert resolved.link_unavailable == {}
            assert resolved.provider_keys == {
                "openai": "codex-b",
                "openai-codex": "codex-b",
            }
            assert set(resolved.provider_key_sources.values()) == {"subscription"}
            assert resolved.subscription_credential_ids["openai"] == codex_b
            assert resolved.link_grant_id == grant.id
            assert resolved.attributed_user_id == user_id
            assert resolved.api_key_id is None
            # The user's own requests still start on their first Codex plan.
            assert (
                await session.get(OrganizationCredential, codex_b)
            ).subscription_activated_at is None

            # Named routers are not open to link tokens.
            assert (
                await routers.resolve_router(
                    session,
                    router_id=router.id,
                    plaintext_api_key=tokens.access_token,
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
                await routers.resolve_router(
                    session,
                    router_id="default",
                    plaintext_api_key=tokens.access_token,
                    client_harness="claude_code",
                )
            assert exhausted.value.code == "subscription_exhausted"
            assert exhausted.value.resets_at is not None
            assert isinstance(exhausted.value, PersonalSubscriptionUnavailableError)

            # A public client's refresh token rotates, and the access token
            # issued before it lives on until its own expiry.
            refreshed = await refresh_link_grant(
                session, client_id=app.id, refresh_token=tokens.refresh_token
            )
            assert refreshed.refresh_token != tokens.refresh_token
            for live in (tokens.access_token, refreshed.access_token):
                assert await authenticate_link_token(session, live) is not None
            # The rotated token coming back at once lost a race with its own
            # rotation: refused, and the grant lives on.
            with pytest.raises(LinkGrantError) as race:
                await refresh_link_grant(
                    session, client_id=app.id, refresh_token=tokens.refresh_token
                )
            assert race.value.code == "refresh_race"
            assert await authenticate_link_token(session, refreshed.access_token)
            # An expired access token says so.
            first = await session.get(
                LinkToken, hashlib.sha256(tokens.access_token.encode()).hexdigest()
            )
            first.expires_at = datetime.now(tz=UTC) - timedelta(seconds=1)
            await session.commit()
            with pytest.raises(LinkTokenRejectedError) as expired:
                await authenticate_link_token(session, tokens.access_token)
            assert expired.value.code == "link_token_expired"
            # Coming back after the race window means it leaked, even days
            # later with tokens issued since: the grant is revoked and its
            # tokens stop at once.
            rotated = await session.get(
                LinkToken, hashlib.sha256(tokens.refresh_token.encode()).hexdigest()
            )
            rotated.rotated_at = datetime.now(tz=UTC) - timedelta(days=3)
            await session.commit()
            refreshed = await refresh_link_grant(
                session, client_id=app.id, refresh_token=refreshed.refresh_token
            )
            with pytest.raises(LinkGrantError) as leaked:
                await refresh_link_grant(
                    session, client_id=app.id, refresh_token=tokens.refresh_token
                )
            assert leaked.value.code == "invalid_grant"
            with pytest.raises(LinkTokenRejectedError) as revoked:
                await routers.resolve_router(
                    session,
                    router_id="default",
                    plaintext_api_key=refreshed.access_token,
                )
            assert revoked.value.code == "grant_revoked"
            assert revoked.value.revoked_by == "reuse_detected"
            assert revoked.value.revoked_at is not None
            with pytest.raises(LinkGrantError):
                await refresh_link_grant(
                    session, client_id=app.id, refresh_token=refreshed.refresh_token
                )
            assert await list_link_grants(session, user_id=user_id) == []
            assert not await revoke_link_grant(
                session, user_id=user_id, grant_id=grant.id
            )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_claude_grant_tells_a_plain_client_why_and_apps_revoke_grants() -> None:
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
            app, _ = await register_link_app(
                session,
                organization_id=None,
                user_id=None,
                name="Open App",
                redirect_uris=[REDIRECT_URI],
            )
            assert app.organization_id is None
            other_app, _ = await register_link_app(
                session,
                organization_id=None,
                user_id=None,
                name="Other App",
                redirect_uris=[REDIRECT_URI],
            )
            code = await approve_link_grant(
                session,
                user_id=user_id,
                organization_id=organization_id,
                client_id=app.id,
                redirect_uri=REDIRECT_URI,
                code_challenge=CHALLENGE,
                credential_ids=[claude],
            )
            tokens = await exchange_link_code(
                session,
                client_id=app.id,
                code=code,
                redirect_uri=REDIRECT_URI,
                code_challenge=CHALLENGE,
            )

            found = await link_grant_for_access_token(session, tokens.access_token)
            assert found is not None
            grant, found_app, subscriptions = found
            assert found_app.id == app.id
            assert [record.id for record in subscriptions] == [claude]

            # A Claude Code plan serves only Claude Code itself.
            with pytest.raises(LinkGrantUnavailableError) as mismatch:
                await routers.resolve_router(
                    session,
                    router_id="default",
                    plaintext_api_key=tokens.access_token,
                )
            assert mismatch.value.code == "subscription_client_mismatch"
            assert "ChatGPT" in str(mismatch.value)
            resolved = await routers.resolve_router(
                session,
                router_id="default",
                plaintext_api_key=tokens.access_token,
                client_harness="claude_code",
            )
            assert resolved is not None
            assert resolved.enabled_models == ("anthropic/claude-opus-5",)
            # No role's model replaces the one a grant's request names.
            assert resolved.role_models.main is None

            # Another app's revoke does nothing, an unknown client is
            # refused, and the owner's ends the grant.
            assert not await revoke_link_token(
                session, client_id=other_app.id, token=tokens.refresh_token
            )
            with pytest.raises(LinkGrantError) as unknown_client:
                await revoke_link_token(
                    session, client_id="lnk_other", token=tokens.refresh_token
                )
            assert unknown_client.value.code == "invalid_client"
            assert await revoke_link_token(
                session, client_id=app.id, token=tokens.access_token
            )
            with pytest.raises(LinkTokenRejectedError) as revoked:
                await link_grant_for_access_token(session, tokens.access_token)
            assert revoked.value.code == "grant_revoked"
            assert revoked.value.revoked_by == "app"
            assert (await session.get(type(grant), grant.id)).revoked_at is not None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_confidential_client_mints_one_model_child_tokens() -> None:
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
            app, secret = await register_link_app(
                session,
                organization_id=organization_id,
                user_id=user_id,
                name="Server",
                redirect_uris=[REDIRECT_URI],
                confidential=True,
            )
            assert secret is not None and secret.startswith("dlk_cs_")
            code = await approve_link_grant(
                session,
                user_id=user_id,
                organization_id=organization_id,
                client_id=app.id,
                redirect_uri=REDIRECT_URI,
                code_challenge=CHALLENGE,
                credential_ids=[codex, claude],
            )
            exchange = {
                "client_id": app.id,
                "code": code,
                "redirect_uri": REDIRECT_URI,
                "code_challenge": CHALLENGE,
            }
            # A confidential client must prove its secret.
            for wrong in (None, "dlk_cs_wrong"):
                with pytest.raises(LinkGrantError) as refused:
                    await exchange_link_code(session, client_secret=wrong, **exchange)
                assert refused.value.code == "invalid_client"
            tokens = await exchange_link_code(session, client_secret=secret, **exchange)
            client = {"client_id": app.id, "client_secret": secret}

            # Its refresh token never rotates, so any number of instances
            # refresh the grant, and every access token they hold is live.
            refreshed = [
                await refresh_link_grant(
                    session, refresh_token=tokens.refresh_token, **client
                )
                for _ in range(3)
            ]
            assert {r.refresh_token for r in refreshed} == {tokens.refresh_token}
            for issued in (tokens, *refreshed):
                assert await authenticate_link_token(session, issued.access_token)
            with pytest.raises(LinkGrantError) as no_secret:
                await refresh_link_grant(
                    session, client_id=app.id, refresh_token=tokens.refresh_token
                )
            assert no_secret.value.code == "invalid_client"

            # The router lists no OpenAI model, so `dari/routing` serves a
            # plain client nothing, yet it may name any OpenAI catalog model;
            # a Claude model is refused with the reason.
            plain = await routers.resolve_router(
                session, router_id="default", plaintext_api_key=tokens.access_token
            )
            assert plain is not None
            assert plain.enabled_models == ()
            assert "openai/gpt-5.6-sol" in (plain.link_models or ())
            assert plain.link_unavailable is not None
            assert (
                plain.link_unavailable["anthropic"]["code"]
                == "subscription_client_mismatch"
            )

            child = await exchange_link_token(
                session,
                subject_token=tokens.access_token,
                models=[("openai/gpt-5.6-sol", "high")],
                expires_in=12 * 60 * 60,
                tags={"run": "r1", "trial": "7"},
                **client,
            )
            assert child.access_token.startswith("dlk_ct_")
            pinned = await routers.resolve_router(
                session, router_id="default", plaintext_api_key=child.access_token
            )
            assert pinned is not None
            assert pinned.enabled_models == ("openai/gpt-5.6-sol",)
            assert pinned.link_models == ("openai/gpt-5.6-sol",)
            assert pinned.link_pins == [
                {"model": "openai/gpt-5.6-sol", "thinking": "high"}
            ]
            assert pinned.link_tags == {"run": "r1", "trial": "7"}
            assert pinned.provider_keys["openai"] == "codex"

            # A child token cannot mint, refresh, or read its grant.
            with pytest.raises(LinkGrantError) as mint:
                await exchange_link_token(
                    session,
                    subject_token=child.access_token,
                    models=[("openai/gpt-5.6-sol", None)],
                    expires_in=60,
                    tags={},
                    **client,
                )
            assert mint.value.code == "invalid_grant"
            with pytest.raises(LinkGrantError):
                await refresh_link_grant(
                    session, refresh_token=child.access_token, **client
                )
            with pytest.raises(LinkGrantError) as read:
                await link_grant_for_access_token(session, child.access_token)
            assert read.value.code == "permission_denied"

            # A child token pinned to a model its plan cannot serve this
            # client is refused with the reason.
            claude_child = await exchange_link_token(
                session,
                subject_token=tokens.access_token,
                models=[("anthropic/claude-opus-5", None)],
                expires_in=60,
                tags={},
                **client,
            )
            with pytest.raises(LinkGrantUnavailableError) as mismatch:
                await routers.resolve_router(
                    session,
                    router_id="default",
                    plaintext_api_key=claude_child.access_token,
                )
            assert mismatch.value.code == "subscription_client_mismatch"

            # Revoking a child token ends only it: a sandbox cannot end the grant.
            assert await revoke_link_token(
                session, token=claude_child.access_token, **client
            )
            assert (
                await authenticate_link_token(session, claude_child.access_token)
                is None
            )
            assert (
                await authenticate_link_token(session, tokens.access_token) is not None
            )

            # The child dies with its grant.
            assert await revoke_link_token(
                session, token=tokens.refresh_token, **client
            )
            with pytest.raises(LinkTokenRejectedError) as dead:
                await authenticate_link_token(session, child.access_token)
            assert dead.value.code == "grant_revoked"
    finally:
        await engine.dispose()
