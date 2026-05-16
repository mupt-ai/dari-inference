from __future__ import annotations

import asyncio
import os
import uuid

import pytest
from sqlalchemy import delete, inspect, select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from agent_host.application import (
    OrganizationInvitationEmail,
    OrganizationMembershipLimitExceededError,
    OrganizationService,
)
from agent_host.contracts import BootstrapUserRequest, CreateOrganizationRequest
from agent_host.db import (
    Organization,
    OrganizationCreditGrant,
    OrganizationMembership,
    User,
    metadata,
)


class _UnexpectedInvitationEmailSender:
    async def send_organization_invitation(
        self,
        invitation: OrganizationInvitationEmail,
    ) -> None:
        raise AssertionError("this test should not send invitation emails")


def _organization_service() -> OrganizationService:
    return OrganizationService(
        invitation_email_sender=_UnexpectedInvitationEmailSender()
    )


async def build_sqlite_engine_and_factory() -> tuple[
    AsyncEngine, async_sessionmaker[AsyncSession]
]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


@pytest.mark.asyncio
async def test_upsert_user_inserts_new_user_then_updates_in_place() -> None:
    engine, session_factory = await build_sqlite_engine_and_factory()
    service = _organization_service()
    try:
        async with session_factory() as session:
            created, is_new_created = await service._upsert_user(
                session,
                supabase_user_id="sup_repeat",
                email="initial@example.test",
                display_name="Initial",
            )
            await session.commit()

        async with session_factory() as session:
            updated, is_new_updated = await service._upsert_user(
                session,
                supabase_user_id="sup_repeat",
                email="updated@example.test",
                display_name="Updated",
            )
            await session.commit()
    finally:
        await engine.dispose()

    assert is_new_created is True
    assert is_new_updated is False
    assert created.id == updated.id
    assert updated.email == "updated@example.test"
    assert updated.display_name == "Updated"


def _postgres_test_url() -> str | None:
    """Return an asyncpg URL for the CI/local Postgres, or None to skip."""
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


@pytest.mark.asyncio
async def test_personal_organization_gets_initial_trial_credit_grant() -> None:
    engine, session_factory = await build_sqlite_engine_and_factory()
    service = _organization_service()
    try:
        async with session_factory() as session:
            response = await service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_personal_credit",
                    email="personal-credit@example.test",
                    display_name="Personal Credit",
                ),
            )
            organization = response.organizations[0]
            grants = (
                (
                    await session.execute(
                        select(OrganizationCreditGrant).where(
                            OrganizationCreditGrant.organization_id == organization.id
                        )
                    )
                )
                .scalars()
                .all()
            )
    finally:
        await engine.dispose()

    assert organization.is_personal is True
    assert organization.outstanding_message_limit == 3
    assert len(grants) == 1
    assert grants[0].amount_usd > 0
    assert grants[0].grant_kind == "trial"


@pytest.mark.asyncio
async def test_created_non_personal_organization_gets_no_initial_trial_credit_grant() -> (
    None
):
    engine, session_factory = await build_sqlite_engine_and_factory()
    service = _organization_service()
    try:
        async with session_factory() as session:
            response = await service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_team_credit",
                    email="team-credit@example.test",
                    display_name="Team Credit",
                ),
            )
            created = await service.create_organization(
                session,
                CreateOrganizationRequest(name="Extra Team"),
                user_id=response.user_id,
            )
            grants = (
                (
                    await session.execute(
                        select(OrganizationCreditGrant).where(
                            OrganizationCreditGrant.organization_id == created.id
                        )
                    )
                )
                .scalars()
                .all()
            )
    finally:
        await engine.dispose()

    assert created.is_personal is False
    assert created.outstanding_message_limit == 3
    assert grants == []


@pytest.mark.asyncio
async def test_create_organization_rejects_more_than_five_active_memberships() -> None:
    engine, session_factory = await build_sqlite_engine_and_factory()
    service = _organization_service()
    try:
        async with session_factory() as session:
            response = await service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_org_limit",
                    email="org-limit@example.test",
                    display_name="Org Limit",
                ),
            )
            for index in range(4):
                await service.create_organization(
                    session,
                    CreateOrganizationRequest(name=f"Extra Team {index}"),
                    user_id=response.user_id,
                )

            with pytest.raises(OrganizationMembershipLimitExceededError):
                await service.create_organization(
                    session,
                    CreateOrganizationRequest(name="One Too Many"),
                    user_id=response.user_id,
                )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_bootstrap_user_handles_parallel_calls_for_same_supabase_user() -> None:
    """Two concurrent bootstraps for one Supabase user must not race the unique index.

    Reproduces the failure mode where React StrictMode fires bootstrap twice on
    mount: with the prior SELECT-then-INSERT path, one of the requests would
    500 with `duplicate key value violates unique constraint
    "users_supabase_user_id_key"`. The fix replaces it with INSERT ... ON
    CONFLICT DO UPDATE so both calls succeed.
    """
    pg_url = _postgres_test_url()
    if pg_url is None:
        pytest.skip(
            "Postgres not configured (set DATABASE_HOST/PORT/NAME/USER/PASSWORD)."
        )

    engine = create_async_engine(pg_url)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    service = _organization_service()
    # Unique per run so this test is safe to point at a shared dev Postgres
    # without trampling other rows.
    supabase_user_id = f"sup_parallel_bootstrap_{uuid.uuid4().hex}"
    email = f"parallel-{uuid.uuid4().hex}@example.test"
    schema_was_empty = False
    try:
        # In CI, `pytest tests` runs against an empty Postgres before the
        # alembic migration check, so we create the schema ourselves and
        # drop it again on the way out. On a migrated dev DB we leave the
        # existing schema and rows alone.
        async with engine.begin() as connection:
            schema_was_empty = not await connection.run_sync(
                lambda sync_conn: inspect(sync_conn).has_table("users")
            )
            if schema_was_empty:
                await connection.run_sync(metadata.create_all)

        async def call_bootstrap() -> str:
            async with session_factory() as session:
                response = await service.bootstrap_user(
                    session,
                    BootstrapUserRequest(
                        supabase_user_id=supabase_user_id,
                        email=email,
                        display_name="Parallel",
                    ),
                )
                return response.user_id

        user_id_a, user_id_b = await asyncio.gather(
            call_bootstrap(),
            call_bootstrap(),
        )

        assert user_id_a == user_id_b

        async with session_factory() as session:
            user = await session.get(User, user_id_a)
            assert user is not None
            assert user.supabase_user_id == supabase_user_id
    finally:
        if schema_was_empty:
            async with engine.begin() as connection:
                await connection.run_sync(metadata.drop_all)
        else:
            user_ids_subq = (
                select(User.id)
                .where(User.supabase_user_id == supabase_user_id)
                .scalar_subquery()
            )
            org_ids_subq = (
                select(Organization.id)
                .where(Organization.personal_owner_user_id.in_(user_ids_subq))
                .scalar_subquery()
            )
            async with session_factory() as session:
                await session.execute(
                    delete(OrganizationMembership).where(
                        OrganizationMembership.user_id.in_(user_ids_subq)
                    )
                )
                await session.execute(
                    delete(OrganizationCreditGrant).where(
                        OrganizationCreditGrant.organization_id.in_(org_ids_subq)
                    )
                )
                await session.execute(
                    delete(Organization).where(Organization.id.in_(org_ids_subq))
                )
                await session.execute(
                    delete(User).where(User.supabase_user_id == supabase_user_id)
                )
                await session.commit()
        await engine.dispose()
