from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from agent_host.application import OrganizationService
from agent_host.application.routing import (
    ModelRouterService,
    ResolvedModelRouter,
    default_model_router_id,
)
from agent_host.application.routing_model_catalog import default_router_configuration
from agent_host.contracts import BootstrapUserRequest, CreateOrganizationApiKeyRequest
from agent_host.db import ModelRouter, ModelRouterEnabledModel, metadata
from agent_host.execution import InsecureTestCredentialCipher

NOW = datetime(2026, 6, 1, tzinfo=UTC)


class FakeManagedKeyResolver:
    def __init__(self, keys: dict[str, str]) -> None:
        self._keys = keys

    def managed_key_for(self, name: str) -> str | None:
        return self._keys.get(name)


class UnexpectedInvitationEmailSender:
    async def send_organization_invitation(self, invitation: object) -> None:
        raise AssertionError("this test should not send invitation emails")


@pytest.mark.asyncio
async def test_default_router_reconciles_drift_atomically_and_requires_runtime_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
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
    router_service = router_service_with_keys(
        organization_service,
        {
            "ANTHROPIC_API_KEY": "managed-anthropic",
            "FIREWORKS_API_KEY": "managed-fireworks",
            "OPENAI_API_KEY": "managed-openai",
        },
    )
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_default_router_reconcile",
                    email="default-router-reconcile@example.test",
                    display_name="Default Router Reconcile",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            created_for_organization = (
                await router_service.resolve_router_for_organization(
                    session,
                    router_id="default",
                    organization_id=organization_id,
                    user_id=bootstrapped.user_id,
                )
            )
            assert created_for_organization is not None
            assert created_for_organization.router_id == default_model_router_id(
                organization_id
            )
            routing_key = await organization_service.create_api_key(
                session,
                organization_id,
                CreateOrganizationApiKeyRequest(label="routing", key_type="routing"),
                user_id=bootstrapped.user_id,
            )
            created = await resolve_default(
                router_service, session, routing_key.api_key
            )
            unchanged = await resolve_default(
                router_service, session, routing_key.api_key
            )

            async def unexpected_lock(
                self: AsyncSession, *args: object, **kwargs: object
            ) -> object:
                raise AssertionError(
                    "steady default resolution must not acquire a row lock"
                )

            with monkeypatch.context() as context:
                context.setattr(AsyncSession, "scalar", unexpected_lock)
                steady_state = await router_service._ensure_default_router(
                    session,
                    organization_id=organization_id,
                    created_by_user_id=bootstrapped.user_id,
                )
            assert steady_state.id == created.router_id == unchanged.router_id

            original_get = AsyncSession.get
            default_router_lookups = 0

            async def simulate_concurrent_creator(
                self: AsyncSession,
                entity: object,
                ident: object,
                *args: object,
                **kwargs: object,
            ) -> object:
                nonlocal default_router_lookups
                if entity is ModelRouter and ident == created.router_id:
                    default_router_lookups += 1
                    if default_router_lookups == 1:
                        return None
                return await original_get(self, entity, ident, *args, **kwargs)

            with monkeypatch.context() as context:
                context.setattr(AsyncSession, "get", simulate_concurrent_creator)
                race_loser = await router_service._ensure_default_router(
                    session,
                    organization_id=organization_id,
                    created_by_user_id=bootstrapped.user_id,
                )
            assert default_router_lookups == 3
            assert race_loser.id == created.router_id

            record = await session.get(ModelRouter, created.router_id)
            assert record is not None
            await introduce_drift(session, record)
            original_scalar = AsyncSession.scalar
            acquired_router_lock = False

            async def observe_router_lock(
                self: AsyncSession, statement: object, *args: object, **kwargs: object
            ) -> object:
                nonlocal acquired_router_lock
                if getattr(statement, "_for_update_arg", None) is not None:
                    acquired_router_lock = True
                return await original_scalar(self, statement, *args, **kwargs)

            with monkeypatch.context() as context:
                context.setattr(AsyncSession, "scalar", observe_router_lock)
                reconciled = await router_service.resolve_router(
                    session,
                    router_id=created.router_id,
                    plaintext_api_key=routing_key.api_key,
                )
            assert reconciled is not None
            assert acquired_router_lock is True
            assert reconciled.router_id == created.router_id
            assert (
                reconciled.enabled_models
                == default_router_configuration().enabled_models
            )
            assert reconciled.provider_keys == {
                "anthropic": "managed-anthropic",
                "fireworks": "managed-fireworks",
                "openai": "managed-openai",
            }
            assert reconciled.routing_strategy == "slm"
            assert reconciled.speculative_routing is True
            assert reconciled.model_fallback_enabled is False

            record = await session.get(ModelRouter, created.router_id)
            assert record is not None
            record.speculative_routing = False
            await session.commit()
            reconciled_for_organization = (
                await router_service.resolve_router_for_organization(
                    session,
                    router_id=created.router_id,
                    organization_id=organization_id,
                    user_id=bootstrapped.user_id,
                )
            )
            assert reconciled_for_organization is not None
            assert reconciled_for_organization.speculative_routing is True

            incomplete_service = router_service_with_keys(
                organization_service,
                {
                    "ANTHROPIC_API_KEY": "managed-anthropic",
                    "OPENAI_API_KEY": "managed-openai",
                },
            )
            with pytest.raises(
                ValueError,
                match="Dari-managed Fireworks provider key is not configured",
            ):
                await resolve_default(incomplete_service, session, routing_key.api_key)

            async def no_model_configs(
                *args: object, **kwargs: object
            ) -> dict[str, object]:
                return {}

            monkeypatch.setattr(
                "agent_host.application.routing.router_model_execution_configs",
                no_model_configs,
            )
            with pytest.raises(RuntimeError, match="has no execution configuration"):
                await resolve_default(router_service, session, routing_key.api_key)
    finally:
        await engine.dispose()


def router_service_with_keys(
    organization_service: OrganizationService,
    keys: dict[str, str],
) -> ModelRouterService:
    return ModelRouterService(
        cipher=InsecureTestCredentialCipher(),
        organization_service=organization_service,
        managed_key_resolver=FakeManagedKeyResolver(keys),
    )


async def resolve_default(
    service: ModelRouterService,
    session: AsyncSession,
    api_key: str,
) -> ResolvedModelRouter:
    resolved = await service.resolve_router(
        session,
        router_id="default",
        plaintext_api_key=api_key,
    )
    assert resolved is not None
    return resolved


async def introduce_drift(session: AsyncSession, router: ModelRouter) -> None:
    router.deleted_at = NOW
    router.name = "Drifted Default"
    router.provider_names = ["openai"]
    router.routing_strategy = "custom"
    router.custom_config_json = {"rules": []}
    router.model_thinking_levels = {}
    router.speculative_routing = False
    router.primary_retries = 3
    router.model_fallback_enabled = True
    router.fallback_requires_different_provider = False
    router.personal_oauth_enabled = True
    router.personal_oauth_fallback_enabled = True
    router.zdr = True
    links = list(
        await session.scalars(
            select(ModelRouterEnabledModel).where(
                ModelRouterEnabledModel.router_id == router.id
            )
        )
    )
    for link in links:
        await session.delete(link)
    await session.flush()
    session.add(
        ModelRouterEnabledModel(
            router_id=router.id,
            model_id="openai/gpt-4.1-mini",
            row_index=0,
            fast_mode=False,
        )
    )
    await session.commit()
