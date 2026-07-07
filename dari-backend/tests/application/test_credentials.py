from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from agent_host.application import (
    OrganizationCredentialNotFoundError,
    OrganizationCredentialService,
    OrganizationPermissionError,
)
from agent_host.contracts import (
    CreateOrganizationCredentialRequest,
    UpsertOrganizationCredentialRequest,
)
from agent_host.db import (
    Organization,
    OrganizationCredential,
    OrganizationMembership,
    User,
    metadata,
)
from agent_host.domain import OrganizationRole
from agent_host.execution import InsecureTestCredentialCipher


async def build_session() -> tuple[AsyncSession, AsyncEngine]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    return session_factory(), engine


async def seed_org(session: AsyncSession) -> None:
    now = datetime.now(UTC)
    session.add_all(
        [
            User(
                id="usr_owner",
                supabase_user_id="sup_owner",
                email="owner@example.test",
                display_name="Owner",
                created_at=now,
            ),
            User(
                id="usr_member",
                supabase_user_id="sup_member",
                email="member@example.test",
                display_name="Member",
                created_at=now,
            ),
            Organization(
                id="org_123",
                name="Support",
                slug="support",
                created_by_user_id="usr_owner",
                created_at=now,
            ),
            OrganizationMembership(
                organization_id="org_123",
                user_id="usr_owner",
                role=OrganizationRole.OWNER,
                created_at=now,
            ),
            OrganizationMembership(
                organization_id="org_123",
                user_id="usr_member",
                role=OrganizationRole.MEMBER,
                created_at=now,
            ),
        ]
    )
    await session.commit()


@pytest.mark.asyncio
async def test_credential_service_upserts_lists_and_soft_deletes_credentials() -> None:
    session, engine = await build_session()
    await seed_org(session)
    service = OrganizationCredentialService(cipher=InsecureTestCredentialCipher())

    created_by_id = await service.create_credential(
        session,
        "org_123",
        CreateOrganizationCredentialRequest(name="ACME_API_KEY", value="sk-acme"),
        user_id="usr_owner",
    )
    created = await service.upsert_credential(
        session,
        "org_123",
        UpsertOrganizationCredentialRequest(name="OPENAI_API_KEY", value="sk-test"),
        user_id="usr_owner",
    )
    listed = await service.list_credentials(session, "org_123", user_id="usr_owner")
    stored = await session.get(OrganizationCredential, created.credential.id)
    deleted = await service.delete_credential(
        session,
        "org_123",
        "OPENAI_API_KEY",
        user_id="usr_owner",
    )
    recreated = await service.create_credential(
        session,
        "org_123",
        CreateOrganizationCredentialRequest(name="OPENAI_API_KEY", value="sk-next"),
        user_id="usr_owner",
    )
    relisted = await service.list_credentials(session, "org_123", user_id="usr_owner")

    assert created_by_id.name == "ACME_API_KEY"
    assert created.created is True
    assert created.credential.name == "OPENAI_API_KEY"
    assert [item.name for item in listed] == ["ACME_API_KEY", "OPENAI_API_KEY"]
    assert stored is not None
    assert stored.ciphertext != "sk-test"
    assert stored.value_fingerprint
    assert deleted.deleted_at is not None
    assert recreated.id == created.credential.id
    assert recreated.deleted_at is None
    assert [item.name for item in relisted] == ["ACME_API_KEY", "OPENAI_API_KEY"]

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_credential_service_rejects_non_admin_members() -> None:
    session, engine = await build_session()
    await seed_org(session)
    service = OrganizationCredentialService(cipher=InsecureTestCredentialCipher())

    with pytest.raises(OrganizationPermissionError):
        await service.list_credentials(session, "org_123", user_id="usr_member")

    with pytest.raises(OrganizationPermissionError):
        await service.create_credential(
            session,
            "org_123",
            CreateOrganizationCredentialRequest(
                name="ACME_API_KEY",
                value="sk-test",
            ),
            user_id="usr_member",
        )

    with pytest.raises(OrganizationPermissionError):
        await service.upsert_credential(
            session,
            "org_123",
            UpsertOrganizationCredentialRequest(
                name="OPENAI_API_KEY",
                value="sk-test",
            ),
            user_id="usr_member",
        )

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_credential_service_reports_unknown_deletes() -> None:
    session, engine = await build_session()
    await seed_org(session)
    service = OrganizationCredentialService(cipher=InsecureTestCredentialCipher())

    with pytest.raises(OrganizationCredentialNotFoundError):
        await service.delete_credential(
            session,
            "org_123",
            "MISSING_KEY",
            user_id="usr_owner",
        )

    await session.close()
    await engine.dispose()
