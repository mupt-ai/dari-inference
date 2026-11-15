from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from agent_host.application import OrganizationService
from agent_host.application.routing import ModelRouterService
from agent_host.contracts import BootstrapUserRequest
from agent_host.db import metadata
from agent_host.execution import InsecureTestCredentialCipher


class NoManagedKeys:
    def managed_key_for(self, name: str) -> str | None:
        return None


class UnexpectedInvitationEmailSender:
    async def send_organization_invitation(self, invitation: object) -> None:
        raise AssertionError("this test should not send invitation emails")


class UnexpectedCredentialResolver:
    async def resolve_user_oauth(self, *args: object, **kwargs: object) -> object:
        raise AssertionError("this test should not resolve subscriptions")

    async def resolve_by_id(self, *args: object) -> object:
        raise AssertionError("this test should not resolve credentials")


@pytest.mark.asyncio
async def test_coding_agents_move_between_routers_and_leave_deleted_ones() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    organization_service = OrganizationService(
        invitation_email_sender=UnexpectedInvitationEmailSender(),
    )
    service = ModelRouterService(
        cipher=InsecureTestCredentialCipher(),
        organization_service=organization_service,
        managed_key_resolver=NoManagedKeys(),
        organization_credential_resolver=UnexpectedCredentialResolver(),
    )

    async def coding_agents(session, organization_id, user_id) -> dict[str, tuple]:
        routers = await service.list_routers(
            session, organization_id, user_id=user_id
        )
        return {router.name: router.coding_agents for router in routers}

    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_coding_agents",
                    email="coding-agents@example.test",
                    display_name="Coding Agents",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            user_id = bootstrapped.user_id
            default = (
                await service.list_routers(session, organization_id, user_id=user_id)
            )[0]

            claude = await service.create_router(
                session,
                organization_id,
                user_id=user_id,
                name="Claude",
                enabled_models=["openai/gpt-5.6-sol"],
                provider_keys={"openai": "sk-claude"},
                coding_agent="claude_code",
            )
            assert claude.coding_agents == ("claude_code",)

            other = await service.create_router(
                session,
                organization_id,
                user_id=user_id,
                name="Other",
                enabled_models=["openai/gpt-5.6-sol"],
                provider_keys={"openai": "sk-other"},
            )
            await service.assign_coding_agent(
                session, organization_id, other.id, "claude_code", user_id=user_id
            )
            await service.assign_coding_agent(
                session, organization_id, other.id, "pi", user_id=user_id
            )
            assert await coding_agents(session, organization_id, user_id) == {
                default.name: (),
                "Claude": (),
                "Other": ("claude_code", "pi"),
            }

            # Pi follows the default router instead of being pinned to it.
            await service.assign_coding_agent(
                session, organization_id, default.id, "pi", user_id=user_id
            )
            assert await coding_agents(session, organization_id, user_id) == {
                default.name: (),
                "Claude": (),
                "Other": ("claude_code",),
            }

            await service.delete_router(
                session, organization_id, other.id, user_id=user_id
            )
            assert await coding_agents(session, organization_id, user_id) == {
                default.name: (),
                "Claude": (),
            }
    finally:
        await engine.dispose()
