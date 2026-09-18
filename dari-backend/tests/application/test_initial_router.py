from __future__ import annotations


import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from agent_host.application import OrganizationService
from agent_host.contracts import ResolvedOrganizationCredential
from agent_host.application.routing import ModelRouterService
from agent_host.application.routing_model_catalog import initial_router_configuration
from agent_host.contracts import (
    BootstrapUserRequest,
    SubscriptionOAuthProvider,
)
from agent_host.db import (
    ModelRouter,
    ModelRouterProviderCredentialBinding,
    OrganizationBillingSubscription,
    metadata,
)
from agent_host.execution import InsecureTestCredentialCipher


class FakeManagedKeyResolver:
    def __init__(self, keys: dict[str, str]) -> None:
        self._keys = keys

    def managed_key_for(self, name: str) -> str | None:
        return self._keys.get(name)


class UnexpectedInvitationEmailSender:
    async def send_organization_invitation(self, invitation: object) -> None:
        raise AssertionError("this test should not send invitation emails")


class FakeUserOAuthResolver:
    async def resolve_user_oauth(
        self,
        user_id: str,
        provider: SubscriptionOAuthProvider,
    ) -> ResolvedOrganizationCredential:
        return ResolvedOrganizationCredential(
            name="OPENAI_CODEX_OAUTH_TOKEN",
            value=f"oauth-access-token-{user_id}",
            credential_scope="user",
            owner_user_id=user_id,
            oauth_provider=provider,
        )

    async def resolve_by_id(
        self, organization_id: str, credential_id: str
    ) -> ResolvedOrganizationCredential:
        raise AssertionError(f"unexpected resolve_by_id call for {credential_id}")


@pytest.mark.asyncio
async def test_initial_router_is_an_ordinary_editable_default_router() -> None:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    organization_service = OrganizationService(
        invitation_email_sender=UnexpectedInvitationEmailSender(),
    )
    service = ModelRouterService(
        cipher=InsecureTestCredentialCipher(),
        organization_service=organization_service,
        managed_key_resolver=FakeManagedKeyResolver(
            {
                "ANTHROPIC_API_KEY": "managed-anthropic",
                "FIREWORKS_API_KEY": "managed-fireworks",
                "OPENAI_API_KEY": "managed-openai",
            }
        ),
        organization_credential_resolver=FakeUserOAuthResolver(),
    )

    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_initial_router",
                    email="initial-router@example.test",
                    display_name="Initial Router",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            user_id = bootstrapped.user_id

            routers = await service.list_routers(
                session,
                organization_id,
                user_id=user_id,
            )
            assert len(routers) == 1
            initial = routers[0]
            config = initial_router_configuration()
            assert initial.name == config.name
            assert initial.is_default
            assert initial.enabled_models == config.enabled_models
            assert initial.provider_key_sources == {
                "fireworks": "managed",
                "openai": "managed",
            }

            await session.execute(
                delete(ModelRouterProviderCredentialBinding).where(
                    ModelRouterProviderCredentialBinding.router_id == initial.id
                )
            )
            await session.commit()
            legacy_initial = await service.get_router(
                session,
                organization_id,
                initial.id,
                user_id=user_id,
            )
            assert legacy_initial.provider_key_sources == {
                "fireworks": "managed",
                "openai": "managed",
            }

            # Personal subscriptions need the Pro plan; grant complimentary Pro.
            session.add(
                OrganizationBillingSubscription(
                    id=f"obs_{organization_id}",
                    organization_id=organization_id,
                    provider="stripe",
                    provider_subscription_id=f"sub_{organization_id}",
                    status="active",
                    cancel_at_period_end=False,
                    complimentary=True,
                )
            )
            await session.commit()

            resolved = await service.resolve_router_for_organization(
                session,
                router_id="default",
                organization_id=organization_id,
                user_id=user_id,
            )
            assert resolved is not None
            assert resolved.router_id == initial.id

            second = await service.create_router(
                session,
                organization_id,
                user_id=user_id,
                name="Second Router",
                enabled_models=["openai/gpt-5.6-sol"],
                provider_keys={"openai": "sk-second"},
            )
            assert not second.is_default

            switched = await service.set_default_router(
                session,
                organization_id,
                second.id,
                user_id=user_id,
            )
            assert switched.is_default
            result = await session.execute(
                select(ModelRouter.id, ModelRouter.is_default).where(
                    ModelRouter.organization_id == organization_id,
                    ModelRouter.deleted_at.is_(None),
                )
            )
            flags = dict(result.all())
            assert flags == {initial.id: False, second.id: True}

            resolved = await service.resolve_router_for_organization(
                session,
                router_id="default",
                organization_id=organization_id,
                user_id=user_id,
            )
            assert resolved is not None
            assert resolved.router_id == second.id

            edited = await service.update_router(
                session,
                organization_id,
                second.id,
                user_id=user_id,
                name="Edited Default",
                enabled_models=["openai/gpt-5.6-sol"],
                provider_keys={},
            )
            assert edited.name == "Edited Default"
            assert edited.is_default

            with pytest.raises(ValueError, match="Choose another default router"):
                await service.delete_router(
                    session,
                    organization_id,
                    second.id,
                    user_id=user_id,
                )

            await service.set_default_router(
                session,
                organization_id,
                initial.id,
                user_id=user_id,
            )
            deleted = await service.delete_router(
                session,
                organization_id,
                second.id,
                user_id=user_id,
            )
            assert deleted.deleted_at is not None
    finally:
        await engine.dispose()
