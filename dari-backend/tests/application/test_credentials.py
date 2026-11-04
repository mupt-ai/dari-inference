from __future__ import annotations

from datetime import UTC, datetime
import json

import pytest
from sqlalchemy import select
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
    CreateProviderCredentialRequest,
    SubscriptionOAuthCredential,
    SubscriptionOAuthProvider,
    UpdateProviderCredentialRequest,
)
from agent_host.db import (
    ModelRouter,
    ModelRouterProviderCredentialBinding,
    Organization,
    OrganizationCredential,
    OrganizationMembership,
    User,
    metadata,
)
from agent_host.domain import OrganizationRole
from agent_host.execution import InsecureTestCredentialCipher
from credential_test_support import StaticProviderKeyChecker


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
async def test_provider_credentials_create_rotate_and_delete_by_stable_id() -> None:
    session, engine = await build_session()
    await seed_org(session)
    cipher = InsecureTestCredentialCipher()
    key_checker = StaticProviderKeyChecker()
    service = OrganizationCredentialService(cipher=cipher, key_checker=key_checker)

    created = await service.create_provider_credential(
        session,
        "org_123",
        CreateProviderCredentialRequest(
            label="OpenRouter Production",
            provider="OpenRouter",
            auth_scheme="api_key",
            value="or-initial",
        ),
        user_id="usr_owner",
    )
    aws_value = json.dumps(
        {
            "type": "aws_sigv4",
            "access_key_id": "AKIAEXAMPLE",
            "secret_access_key": "aws-secret",
            "session_token": "aws-session-token",
            "region": "us-east-1",
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    aws = await service.create_provider_credential(
        session,
        "org_123",
        CreateProviderCredentialRequest(
            label="Bedrock Production",
            provider="amazon-bedrock",
            auth_scheme="aws_sigv4",
            value=aws_value,
        ),
        user_id="usr_owner",
    )
    rotated = await service.update_provider_credential(
        session,
        "org_123",
        created.id,
        UpdateProviderCredentialRequest(
            label="OpenRouter Primary",
            auth_scheme="api_key",
            value="or-rotated",
        ),
        user_id="usr_owner",
    )
    aws_region_updated = await service.update_provider_credential(
        session,
        "org_123",
        aws.id,
        UpdateProviderCredentialRequest(
            label="Bedrock Production",
            region="us-west-2",
        ),
        user_id="usr_owner",
    )

    record = await session.get(OrganizationCredential, created.id)
    aws_record = await session.get(OrganizationCredential, aws.id)
    assert record is not None
    assert aws_record is not None
    assert created.provider == "openrouter"
    assert created.auth_scheme == "api_key"
    assert created.name.startswith("PROVIDER_OPENROUTER_")
    assert rotated.id == created.id
    assert rotated.label == "OpenRouter Primary"
    assert await cipher.decrypt(record.ciphertext, key_name=record.kms_key_name) == (
        "or-rotated"
    )
    assert aws.provider == "amazon-bedrock"
    assert aws.auth_scheme == "aws_sigv4"
    assert aws.safe_metadata == {"region": "us-east-1"}
    assert aws_region_updated.safe_metadata == {"region": "us-west-2"}
    # Only new API key values are checked: not AWS material or metadata edits.
    assert key_checker.checked == [
        ("openrouter", "or-initial"),
        ("openrouter", "or-rotated"),
    ]
    assert json.loads(
        await cipher.decrypt(
            aws_record.ciphertext,
            key_name=aws_record.kms_key_name,
        )
    ) == {
        "type": "aws_sigv4",
        "access_key_id": "AKIAEXAMPLE",
        "secret_access_key": "aws-secret",
        "session_token": "aws-session-token",
        "region": "us-west-2",
    }

    with pytest.raises(
        ValueError,
        match="authentication type cannot change",
    ):
        await service.update_provider_credential(
            session,
            "org_123",
            created.id,
            UpdateProviderCredentialRequest(
                label="OpenRouter Primary",
                auth_scheme="aws_sigv4",
                value=aws_value,
            ),
            user_id="usr_owner",
        )

    deleted = await service.delete_provider_credential(
        session,
        "org_123",
        aws.id,
        user_id="usr_owner",
    )
    assert deleted.deleted_at is not None

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_provider_credentials_refuse_keys_the_provider_rejects() -> None:
    session, engine = await build_session()
    await seed_org(session)
    cipher = InsecureTestCredentialCipher()
    service = OrganizationCredentialService(
        cipher=cipher,
        key_checker=StaticProviderKeyChecker(rejected=frozenset({"sk-revoked"})),
    )

    with pytest.raises(ValueError, match="openai rejected this API key"):
        await service.create_provider_credential(
            session,
            "org_123",
            CreateProviderCredentialRequest(
                label="OpenAI",
                provider="openai",
                auth_scheme="api_key",
                value="sk-revoked",
            ),
            user_id="usr_owner",
        )
    created = await service.create_provider_credential(
        session,
        "org_123",
        CreateProviderCredentialRequest(
            label="OpenAI", provider="openai", auth_scheme="api_key", value="sk-good"
        ),
        user_id="usr_owner",
    )
    with pytest.raises(ValueError, match="openai rejected this API key"):
        await service.update_provider_credential(
            session,
            "org_123",
            created.id,
            UpdateProviderCredentialRequest(label="OpenAI", value="sk-revoked"),
            user_id="usr_owner",
        )

    records = (await session.execute(select(OrganizationCredential))).scalars().all()
    assert [record.id for record in records] == [created.id]
    assert (
        await cipher.decrypt(records[0].ciphertext, key_name=records[0].kms_key_name)
        == "sk-good"
    )

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_provider_credentials_store_aws_assume_role_without_secrets() -> None:
    session, engine = await build_session()
    await seed_org(session)
    cipher = InsecureTestCredentialCipher()
    service = OrganizationCredentialService(
        cipher=cipher, key_checker=StaticProviderKeyChecker()
    )

    role_value = json.dumps(
        {
            "type": "aws_assume_role",
            "role_arn": "arn:aws:iam::123456789012:role/dari-bedrock",
            "external_id": "org_123",
            "region": "us-east-1",
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    created = await service.create_provider_credential(
        session,
        "org_123",
        CreateProviderCredentialRequest(
            label="Bedrock Role",
            provider="amazon-bedrock",
            auth_scheme="aws_assume_role",
            value=role_value,
        ),
        user_id="usr_owner",
    )
    assert created.auth_scheme == "aws_assume_role"
    assert created.safe_metadata == {
        "region": "us-east-1",
        "role_arn": "arn:aws:iam::123456789012:role/dari-bedrock",
        "external_id": "org_123",
    }

    region_updated = await service.update_provider_credential(
        session,
        "org_123",
        created.id,
        UpdateProviderCredentialRequest(label="Bedrock Role", region="eu-west-1"),
        user_id="usr_owner",
    )
    assert region_updated.safe_metadata["region"] == "eu-west-1"

    with pytest.raises(ValueError, match="role ARN is invalid"):
        await service.create_provider_credential(
            session,
            "org_123",
            CreateProviderCredentialRequest(
                label="Bedrock Role",
                provider="amazon-bedrock",
                auth_scheme="aws_assume_role",
                value=json.dumps(
                    {
                        "type": "aws_assume_role",
                        "role_arn": "not-an-arn",
                        "external_id": "org_123",
                        "region": "us-east-1",
                    }
                ),
            ),
            user_id="usr_owner",
        )
    with pytest.raises(ValueError, match="only supported for Amazon Bedrock"):
        await service.create_provider_credential(
            session,
            "org_123",
            CreateProviderCredentialRequest(
                label="OpenRouter Role",
                provider="openrouter",
                auth_scheme="aws_assume_role",
                value=role_value,
            ),
            user_id="usr_owner",
        )

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_credential_service_rejects_deleting_router_bound_credential() -> None:
    session, engine = await build_session()
    await seed_org(session)
    service = OrganizationCredentialService(
        cipher=InsecureTestCredentialCipher(), key_checker=StaticProviderKeyChecker()
    )
    created = await service.create_provider_credential(
        session,
        "org_123",
        CreateProviderCredentialRequest(
            label="OpenAI Production",
            provider="openai",
            auth_scheme="api_key",
            value="sk-test",
        ),
        user_id="usr_owner",
    )
    session.add(
        ModelRouter(
            id="rtr_bound",
            organization_id="org_123",
            name="Bound Router",
            provider_names=["openai"],
            created_by_user_id="usr_owner",
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
            deleted_at=None,
        )
    )
    await session.flush()
    session.add(
        ModelRouterProviderCredentialBinding(
            router_id="rtr_bound",
            provider="openai",
            source="credential",
            credential_id=created.id,
        )
    )
    await session.commit()

    with pytest.raises(ValueError, match="used by model router 'rtr_bound'"):
        await service.delete_provider_credential(
            session,
            "org_123",
            created.id,
            user_id="usr_owner",
        )
    record = await session.get(OrganizationCredential, created.id)
    assert record is not None
    assert record.deleted_at is None

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_non_admin_members_manage_only_their_personal_oauth() -> None:
    session, engine = await build_session()
    await seed_org(session)
    service = OrganizationCredentialService(
        cipher=InsecureTestCredentialCipher(), key_checker=StaticProviderKeyChecker()
    )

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
        await service.create_provider_credential(
            session,
            "org_123",
            CreateProviderCredentialRequest(
                label="OpenAI Production",
                provider="openai",
                auth_scheme="api_key",
                value="sk-test",
            ),
            user_id="usr_member",
        )

    deleted = await service.delete_user_credential(
        session,
        "org_123",
        "OPENAI_CODEX_OAUTH_TOKEN",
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
    service = OrganizationCredentialService(
        cipher=cipher, key_checker=StaticProviderKeyChecker()
    )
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
        await service.delete_user_credential(
            session,
            "org_456",
            "OPENAI_CODEX_OAUTH_TOKEN",
            user_id="usr_member",
        )

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_credential_service_reports_unknown_deletes() -> None:
    session, engine = await build_session()
    await seed_org(session)
    service = OrganizationCredentialService(
        cipher=InsecureTestCredentialCipher(), key_checker=StaticProviderKeyChecker()
    )

    with pytest.raises(OrganizationCredentialNotFoundError):
        await service.delete_user_credential(
            session,
            "org_123",
            "MISSING_KEY",
            user_id="usr_owner",
        )

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_provider_credentials_store_azure_endpoints_as_safe_metadata() -> None:
    session, engine = await build_session()
    await seed_org(session)
    cipher = InsecureTestCredentialCipher()
    service = OrganizationCredentialService(
        cipher=cipher, key_checker=StaticProviderKeyChecker()
    )

    azure_value = json.dumps(
        {
            "type": "azure_api_key",
            "api_key": "azure-key",
            "endpoint": "https://dari.services.ai.azure.com",
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    created = await service.create_provider_credential(
        session,
        "org_123",
        CreateProviderCredentialRequest(
            label="Azure Production",
            provider="azure",
            auth_scheme="azure_api_key",
            value=azure_value,
        ),
        user_id="usr_owner",
    )
    assert created.provider == "azure"
    assert created.auth_scheme == "azure_api_key"
    assert created.name.startswith("PROVIDER_AZURE_")
    assert created.safe_metadata == {"endpoint": "https://dari.services.ai.azure.com"}

    moved = await service.update_provider_credential(
        session,
        "org_123",
        created.id,
        UpdateProviderCredentialRequest(
            label="Azure Production",
            endpoint="https://dari-eu.openai.azure.com",
        ),
        user_id="usr_owner",
    )
    assert moved.id == created.id
    assert moved.safe_metadata == {"endpoint": "https://dari-eu.openai.azure.com"}
    record = await session.get(OrganizationCredential, created.id)
    assert record is not None
    assert json.loads(
        await cipher.decrypt(record.ciphertext, key_name=record.kms_key_name)
    ) == {
        "type": "azure_api_key",
        "api_key": "azure-key",
        "endpoint": "https://dari-eu.openai.azure.com",
    }

    with pytest.raises(ValueError, match="only supported for the Microsoft Azure"):
        await service.create_provider_credential(
            session,
            "org_123",
            CreateProviderCredentialRequest(
                label="OpenAI Azure Key",
                provider="openai",
                auth_scheme="azure_api_key",
                value=azure_value,
            ),
            user_id="usr_owner",
        )
    with pytest.raises(ValueError, match="only supported for the Microsoft Azure"):
        await service.create_provider_credential(
            session,
            "org_123",
            CreateProviderCredentialRequest(
                label="Azure Without Endpoint",
                provider="azure",
                auth_scheme="api_key",
                value="azure-key",
            ),
            user_id="usr_owner",
        )
    with pytest.raises(ValueError, match="resource origin"):
        await service.create_provider_credential(
            session,
            "org_123",
            CreateProviderCredentialRequest(
                label="Azure With Path",
                provider="azure",
                auth_scheme="azure_api_key",
                value=json.dumps(
                    {
                        "type": "azure_api_key",
                        "api_key": "azure-key",
                        "endpoint": "https://dari.services.ai.azure.com/openai/v1",
                    }
                ),
            ),
            user_id="usr_owner",
        )
    openrouter = await service.create_provider_credential(
        session,
        "org_123",
        CreateProviderCredentialRequest(
            label="OpenRouter",
            provider="openrouter",
            auth_scheme="api_key",
            value="or-key",
        ),
        user_id="usr_owner",
    )
    with pytest.raises(
        ValueError, match="Only Microsoft Azure credentials have an endpoint"
    ):
        await service.update_provider_credential(
            session,
            "org_123",
            openrouter.id,
            UpdateProviderCredentialRequest(
                label="OpenRouter",
                endpoint="https://dari.services.ai.azure.com",
            ),
            user_id="usr_owner",
        )

    await session.close()
    await engine.dispose()
