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
    serialize_subscription_oauth_credential,
)
from agent_host.contracts import (
    CreateOrganizationCredentialRequest,
    SubscriptionOAuthCredential,
    SubscriptionOAuthProvider,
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
async def test_user_oauth_and_organization_secret_with_same_name_do_not_conflict() -> (
    None
):
    session, engine = await build_session()
    await seed_org(session)
    cipher = InsecureTestCredentialCipher()
    service = OrganizationCredentialService(cipher=cipher)
    credential = SubscriptionOAuthCredential(
        provider=SubscriptionOAuthProvider.OPENAI_CODEX,
        access_token="oauth-access",
        refresh_token="oauth-refresh",
        expires_at=datetime.now(tz=UTC),
    )
    stored = await service.upsert_oauth_credential(
        session,
        "org_123",
        name="OPENAI_CODEX_OAUTH_TOKEN",
        credential=credential,
        encrypted_value=await cipher.encrypt(
            serialize_subscription_oauth_credential(credential)
        ),
        user_id="usr_owner",
    )

    organization_secret = await service.upsert_credential(
        session,
        "org_123",
        UpsertOrganizationCredentialRequest(
            name="OPENAI_CODEX_OAUTH_TOKEN",
            value="organization-secret",
        ),
        user_id="usr_owner",
    )
    listed = await service.list_credentials(
        session,
        "org_123",
        user_id="usr_owner",
    )

    assert organization_secret.credential.id != stored.credential.id
    assert [item.credential_scope for item in listed] == ["organization", "user"]
    assert [item.name for item in listed] == [
        "OPENAI_CODEX_OAUTH_TOKEN",
        "OPENAI_CODEX_OAUTH_TOKEN",
    ]

    deleted = await service.delete_credential(
        session,
        "org_123",
        "OPENAI_CODEX_OAUTH_TOKEN",
        credential_scope="organization",
        user_id="usr_owner",
    )
    oauth_record = await session.get(OrganizationCredential, stored.credential.id)
    secret_record = await session.get(
        OrganizationCredential, organization_secret.credential.id
    )
    assert deleted.id == organization_secret.credential.id
    assert oauth_record is not None and oauth_record.deleted_at is None
    assert secret_record is not None and secret_record.deleted_at is not None
    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_non_admin_members_manage_only_their_personal_oauth() -> None:
    session, engine = await build_session()
    await seed_org(session)
    service = OrganizationCredentialService(cipher=InsecureTestCredentialCipher())

    credential = SubscriptionOAuthCredential(
        provider=SubscriptionOAuthProvider.OPENAI_CODEX,
        access_token="member-access",
        refresh_token="member-refresh",
        expires_at=datetime.now(tz=UTC),
    )
    personal = await service.upsert_oauth_credential(
        session,
        "org_123",
        name="OPENAI_CODEX_OAUTH_TOKEN",
        credential=credential,
        encrypted_value=await InsecureTestCredentialCipher().encrypt(
            serialize_subscription_oauth_credential(credential)
        ),
        user_id="usr_member",
    )
    listed = await service.list_credentials(session, "org_123", user_id="usr_member")

    assert [item.id for item in listed] == [personal.credential.id]
    assert listed[0].credential_scope == "user"
    assert listed[0].owner_user_id == "usr_member"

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

    with pytest.raises(OrganizationPermissionError):
        await service.delete_credential(
            session,
            "org_123",
            "OPENAI_API_KEY",
            user_id="usr_member",
        )

    deleted = await service.delete_credential(
        session,
        "org_123",
        "OPENAI_CODEX_OAUTH_TOKEN",
        credential_scope="user",
        user_id="usr_member",
    )
    assert deleted.id == personal.credential.id
    assert deleted.deleted_at is not None

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_personal_oauth_is_global_but_private_to_its_owner() -> None:
    session, engine = await build_session()
    await seed_org(session)
    now = datetime.now(UTC)
    session.add_all(
        [
            Organization(
                id="org_456",
                name="Engineering",
                slug="engineering",
                created_by_user_id="usr_owner",
                created_at=now,
            ),
            OrganizationMembership(
                organization_id="org_456",
                user_id="usr_owner",
                role=OrganizationRole.OWNER,
                created_at=now,
            ),
            OrganizationMembership(
                organization_id="org_456",
                user_id="usr_member",
                role=OrganizationRole.MEMBER,
                created_at=now,
            ),
        ]
    )
    await session.commit()
    cipher = InsecureTestCredentialCipher()
    service = OrganizationCredentialService(cipher=cipher)
    credential = SubscriptionOAuthCredential(
        provider=SubscriptionOAuthProvider.OPENAI_CODEX,
        access_token="owner-access",
        refresh_token="owner-refresh",
        expires_at=now,
    )
    stored = await service.upsert_oauth_credential(
        session,
        "org_123",
        name="OPENAI_CODEX_OAUTH_TOKEN",
        credential=credential,
        encrypted_value=await cipher.encrypt(
            serialize_subscription_oauth_credential(credential)
        ),
        user_id="usr_owner",
    )

    owner_other_org = await service.list_credentials(
        session, "org_456", user_id="usr_owner"
    )
    member_other_org = await service.list_credentials(
        session, "org_456", user_id="usr_member"
    )

    assert [item.id for item in owner_other_org] == [stored.credential.id]
    assert member_other_org == []
    with pytest.raises(OrganizationCredentialNotFoundError):
        await service.delete_credential(
            session,
            "org_456",
            "OPENAI_CODEX_OAUTH_TOKEN",
            credential_scope="user",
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
