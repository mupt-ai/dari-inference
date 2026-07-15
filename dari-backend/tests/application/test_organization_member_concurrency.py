from __future__ import annotations

import asyncio
import os
import uuid

import pytest
from sqlalchemy import delete, func, inspect, select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from agent_host.application import (
    OrganizationInvitationEmail,
    OrganizationMemberRoleConflictError,
    OrganizationMemberService,
    OrganizationPermissionError,
    OrganizationService,
)
from agent_host.contracts import UpdateOrganizationMemberRoleRequest
from agent_host.db import Organization, OrganizationMembership, User, metadata
from agent_host.domain import OrganizationRole


class _UnexpectedInvitationEmailSender:
    async def send_organization_invitation(
        self,
        invitation: OrganizationInvitationEmail,
    ) -> None:
        raise AssertionError("role concurrency tests do not send invitations")


def _postgres_test_url() -> str | None:
    url = os.environ.get("DATABASE_URL")
    if url:
        return url.replace("postgresql://", "postgresql+asyncpg://", 1)
    host = os.environ.get("DATABASE_HOST")
    name = os.environ.get("DATABASE_NAME")
    user = os.environ.get("DATABASE_USER")
    password = os.environ.get("DATABASE_PASSWORD")
    if not (host and name and user and password):
        return None
    port = os.environ.get("DATABASE_PORT", "5432")
    return f"postgresql+asyncpg://{user}:{password}@{host}:{port}/{name}"


async def _create_schema_if_empty(engine: AsyncEngine) -> bool:
    """Create tables for CI, while preserving an already-migrated dev database."""
    async with engine.begin() as connection:
        schema_was_empty = not await connection.run_sync(
            lambda sync_connection: inspect(sync_connection).has_table("users")
        )
        if schema_was_empty:
            await connection.run_sync(metadata.create_all)
    return schema_was_empty


async def _drop_test_schema(engine: AsyncEngine) -> None:
    async with engine.begin() as connection:
        await connection.run_sync(metadata.drop_all)


async def _seed_owner_organization(
    session: AsyncSession,
    *,
    owner_count: int,
) -> tuple[str, list[str]]:
    suffix = uuid.uuid4().hex
    users = [
        User(
            id=f"usr_role_race_{index}_{suffix}",
            supabase_user_id=f"sup_role_race_{index}_{suffix}",
            email=f"role-race-{index}-{suffix}@example.test",
            display_name=f"Race Owner {index}",
        )
        for index in range(owner_count)
    ]
    organization_id = f"org_role_race_{suffix}"
    organization = Organization(
        id=organization_id,
        name="Role Race Test",
        slug=f"role-race-{suffix}",
        created_by_user_id=users[0].id,
        personal_owner_user_id=None,
    )
    session.add_all([*users, organization])
    await session.flush()
    session.add_all(
        [
            OrganizationMembership(
                organization_id=organization_id,
                user_id=user.id,
                role=OrganizationRole.OWNER,
            )
            for user in users
        ]
    )
    await session.commit()
    return organization_id, [user.id for user in users]


async def _change_owner_role(
    session_factory: async_sessionmaker[AsyncSession],
    service: OrganizationMemberService,
    *,
    organization_id: str,
    actor_user_id: str,
    target_user_id: str,
):
    async with session_factory() as session:
        return await service.update_role(
            session,
            organization_id,
            target_user_id,
            UpdateOrganizationMemberRoleRequest(
                role=OrganizationRole.ADMIN,
                expected_role=OrganizationRole.OWNER,
            ),
            user_id=actor_user_id,
        )


async def _owner_count(
    session_factory: async_sessionmaker[AsyncSession],
    organization_id: str,
) -> int:
    async with session_factory() as session:
        count = await session.scalar(
            select(func.count())
            .select_from(OrganizationMembership)
            .where(
                OrganizationMembership.organization_id == organization_id,
                OrganizationMembership.role == OrganizationRole.OWNER,
            )
        )
        return int(count or 0)


async def _cleanup(
    session_factory: async_sessionmaker[AsyncSession],
    organization_id: str,
    user_ids: list[str],
) -> None:
    async with session_factory() as session:
        await session.execute(
            delete(OrganizationMembership).where(
                OrganizationMembership.organization_id == organization_id
            )
        )
        await session.execute(
            delete(Organization).where(Organization.id == organization_id)
        )
        await session.execute(delete(User).where(User.id.in_(user_ids)))
        await session.commit()


@pytest.mark.asyncio
async def test_concurrent_self_demotions_always_leave_one_owner() -> None:
    database_url = _postgres_test_url()
    if database_url is None:
        pytest.skip("PostgreSQL is required for row-lock concurrency coverage")
    engine = create_async_engine(database_url)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    organization_service = OrganizationService(
        invitation_email_sender=_UnexpectedInvitationEmailSender()
    )
    service = OrganizationMemberService(organization_service)
    organization_id = ""
    user_ids: list[str] = []
    schema_was_empty = False
    try:
        schema_was_empty = await _create_schema_if_empty(engine)
        async with session_factory() as session:
            organization_id, user_ids = await _seed_owner_organization(
                session,
                owner_count=3,
            )
        results = await asyncio.wait_for(
            asyncio.gather(
                *[
                    _change_owner_role(
                        session_factory,
                        service,
                        organization_id=organization_id,
                        actor_user_id=user_id,
                        target_user_id=user_id,
                    )
                    for user_id in user_ids
                ],
                return_exceptions=True,
            ),
            timeout=10,
        )

        assert sum(not isinstance(result, BaseException) for result in results) == 2
        assert (
            sum(
                isinstance(result, OrganizationMemberRoleConflictError)
                for result in results
            )
            == 1
        )
        assert await _owner_count(session_factory, organization_id) == 1
    finally:
        if organization_id:
            await _cleanup(session_factory, organization_id, user_ids)
        if schema_was_empty:
            await _drop_test_schema(engine)
        await engine.dispose()


@pytest.mark.asyncio
async def test_concurrent_owner_demotions_cannot_remove_each_other() -> None:
    database_url = _postgres_test_url()
    if database_url is None:
        pytest.skip("PostgreSQL is required for row-lock concurrency coverage")
    engine = create_async_engine(database_url)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    organization_service = OrganizationService(
        invitation_email_sender=_UnexpectedInvitationEmailSender()
    )
    service = OrganizationMemberService(organization_service)
    organization_id = ""
    user_ids: list[str] = []
    schema_was_empty = False
    try:
        schema_was_empty = await _create_schema_if_empty(engine)
        async with session_factory() as session:
            organization_id, user_ids = await _seed_owner_organization(
                session,
                owner_count=2,
            )
        results = await asyncio.wait_for(
            asyncio.gather(
                _change_owner_role(
                    session_factory,
                    service,
                    organization_id=organization_id,
                    actor_user_id=user_ids[0],
                    target_user_id=user_ids[1],
                ),
                _change_owner_role(
                    session_factory,
                    service,
                    organization_id=organization_id,
                    actor_user_id=user_ids[1],
                    target_user_id=user_ids[0],
                ),
                return_exceptions=True,
            ),
            timeout=10,
        )

        assert sum(not isinstance(result, BaseException) for result in results) == 1
        assert (
            sum(isinstance(result, OrganizationPermissionError) for result in results)
            == 1
        )
        assert await _owner_count(session_factory, organization_id) == 1
    finally:
        if organization_id:
            await _cleanup(session_factory, organization_id, user_ids)
        if schema_was_empty:
            await _drop_test_schema(engine)
        await engine.dispose()
