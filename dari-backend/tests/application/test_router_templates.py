from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool
import pytest

from agent_host.application import (
    EvalNotFoundError,
    OrganizationService,
    RouterTemplateService,
)
from agent_host.contracts import BootstrapUserRequest
from agent_host.db import Eval, metadata


NOW = datetime(2026, 7, 16, tzinfo=UTC)


class _UnexpectedInvitationEmailSender:
    async def send_organization_invitation(self, invitation: object) -> None:
        raise AssertionError("this test should not send invitation emails")


async def _build_sqlite_engine_and_factory() -> tuple[
    AsyncEngine,
    async_sessionmaker[AsyncSession],
]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


@pytest.mark.asyncio
async def test_router_template_publish_lifecycle_and_public_visibility() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service = OrganizationService(
        invitation_email_sender=_UnexpectedInvitationEmailSender(),
    )
    service = RouterTemplateService()
    try:
        async with session_factory() as session:
            admin = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_template_admin",
                    email="avyay@mupt.ai",
                    display_name="Template Admin",
                ),
            )
            customer = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_template_customer",
                    email="template-customer@example.test",
                    display_name="Template Customer",
                ),
            )
            public_eval = Eval(
                id="evl_template_public",
                organization_id=None,
                name="Public Template Eval",
                description=None,
                min_score=0,
                max_score=100,
                created_by_user_id=None,
                created_at=NOW,
                updated_at=NOW,
                deleted_at=None,
            )
            session.add(public_eval)
            await session.commit()

            template = await service.create_template(
                session,
                user_id=admin.user_id,
                name=" Coding Router ",
                description=" A strong default. ",
                enabled_models=["openai/gpt-4.1-mini"],
                eval_ids=[public_eval.id],
                model_thinking_levels={"openai/gpt-4.1-mini": ["off"]},
                primary_retries=3,
                model_fallback_enabled=True,
                fallback_requires_different_provider=False,
            )

            assert template.name == "Coding Router"
            assert template.description == "A strong default."
            assert template.published_at is None
            assert template.config.provider_key_sources == {"openai": "managed"}
            assert template.config.primary_retries == 3
            assert template.config.model_fallback_enabled is True
            assert template.config.fallback_requires_different_provider is False
            assert (
                await service.list_published_templates(
                    session,
                    customer.organizations[0].id,
                    user_id=customer.user_id,
                )
                == []
            )

            published = await service.publish_template(session, template.id)
            visible = await service.list_published_templates(
                session,
                customer.organizations[0].id,
                user_id=customer.user_id,
            )
            assert published.published_at is not None
            assert [item.id for item in visible] == [template.id]
            assert visible[0].config.eval_ids == [public_eval.id]

            await service.update_template(
                session,
                template.id,
                name="Updated Coding Router",
                description=None,
                enabled_models=["openai/gpt-4.1-mini"],
                model_thinking_levels={"openai/gpt-4.1-mini": ["off"]},
            )
            updated = await service.get_admin_template(session, template.id)
            assert updated.name == "Updated Coding Router"
            assert updated.published_at is not None

            unpublished = await service.unpublish_template(session, template.id)
            assert unpublished.published_at is None
            assert (
                await service.list_published_templates(
                    session,
                    customer.organizations[0].id,
                    user_id=customer.user_id,
                )
                == []
            )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_router_template_rejects_organization_owned_eval() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service = OrganizationService(
        invitation_email_sender=_UnexpectedInvitationEmailSender(),
    )
    service = RouterTemplateService()
    try:
        async with session_factory() as session:
            admin = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_private_eval_admin",
                    email="avyay@mupt.ai",
                    display_name="Template Admin",
                ),
            )
            private_eval = Eval(
                id="evl_template_private",
                organization_id=admin.organizations[0].id,
                name="Private Eval",
                description=None,
                min_score=0,
                max_score=100,
                created_by_user_id=admin.user_id,
                created_at=NOW,
                updated_at=NOW,
                deleted_at=None,
            )
            session.add(private_eval)
            await session.commit()

            with pytest.raises(EvalNotFoundError, match="only use public evals"):
                await service.create_template(
                    session,
                    user_id=admin.user_id,
                    name="Invalid Template",
                    description=None,
                    enabled_models=["openai/gpt-4.1-mini"],
                    eval_ids=[private_eval.id],
                    model_thinking_levels={"openai/gpt-4.1-mini": ["off"]},
                )
    finally:
        await engine.dispose()
