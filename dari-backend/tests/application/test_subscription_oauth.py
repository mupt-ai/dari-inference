from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
import json
from typing import Any, cast

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from agent_host.application import (
    OrganizationCredentialNotFoundError,
    OrganizationCredentialOAuthService,
    OrganizationCredentialService,
    deserialize_subscription_oauth_credential,
    live_user_subscriptions,
    serialize_subscription_oauth_credential,
)
from agent_host.contracts import (
    SubscriptionOAuthAuthorization,
    SubscriptionOAuthCredential,
    SubscriptionOAuthProvider,
    SubscriptionUsageWindow,
)
from agent_host.db import (
    Organization,
    OrganizationCredential,
    OrganizationMembership,
    User,
    metadata,
)
from agent_host.domain import OrganizationRole
from agent_host.execution import (
    InsecureTestCredentialCipher,
    OrganizationCredentialResolver,
)
from credential_test_support import StaticProviderKeyChecker


class FakeOAuthClient:
    def __init__(self) -> None:
        self.refreshes = 0
        self.account_email: str | None = None

    async def start(
        self,
        provider: SubscriptionOAuthProvider,
    ) -> SubscriptionOAuthAuthorization:
        return SubscriptionOAuthAuthorization(
            authorization_url=f"https://auth.example.test/{provider.value}",
            expires_at=datetime.now(tz=UTC) + timedelta(minutes=10),
            flow_payload={"nonce": "flow-nonce"},
            user_code="ABCD-EFGH",
        )

    async def complete(
        self,
        provider: SubscriptionOAuthProvider,
        *,
        flow_payload: dict[str, object],
        authorization_response: str,
    ) -> SubscriptionOAuthCredential:
        assert flow_payload == {"nonce": "flow-nonce"}
        assert authorization_response == "authorization-code"
        return replace(
            subscription_credential(provider), account_email=self.account_email
        )

    async def refresh(
        self,
        credential: SubscriptionOAuthCredential,
    ) -> SubscriptionOAuthCredential:
        self.refreshes += 1
        return SubscriptionOAuthCredential(
            provider=credential.provider,
            access_token="refreshed-access",
            refresh_token="refreshed-refresh",
            expires_at=datetime.now(tz=UTC) + timedelta(hours=2),
            account_id=credential.account_id,
            plan="Pro",
        )


def subscription_credential(
    provider: SubscriptionOAuthProvider,
    *,
    expired: bool = False,
) -> SubscriptionOAuthCredential:
    return SubscriptionOAuthCredential(
        provider=provider,
        access_token=f"{provider.value}-access",
        refresh_token=f"{provider.value}-refresh",
        expires_at=datetime.now(tz=UTC)
        + (timedelta(minutes=-1) if expired else timedelta(hours=1)),
        account_id="account-123",
    )


async def build_database():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        now = datetime.now(tz=UTC)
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
                    id="usr_admin",
                    supabase_user_id="sup_admin",
                    email="admin@example.test",
                    display_name="Admin",
                    created_at=now,
                ),
                Organization(
                    id="org_123",
                    name="Test Org",
                    slug="test-org",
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
                    user_id="usr_admin",
                    role=OrganizationRole.ADMIN,
                    created_at=now,
                ),
            ]
        )
        await session.commit()
    return engine, session_factory


@pytest.mark.asyncio
async def test_oauth_service_starts_completes_and_replaces_subscription() -> None:
    engine, session_factory = await build_database()
    cipher = InsecureTestCredentialCipher()
    fake_client = FakeOAuthClient()
    service = OrganizationCredentialOAuthService(
        cipher=cipher,
        credential_service=OrganizationCredentialService(
            cipher=cipher, key_checker=StaticProviderKeyChecker()
        ),
        oauth_client=fake_client,
    )
    async with session_factory() as session:
        started = await service.start(
            session,
            "org_123",
            SubscriptionOAuthProvider.OPENAI_CODEX,
            user_id="usr_owner",
        )
        completed = await service.complete(
            session,
            "org_123",
            session_token=started.session_token,
            authorization_response="authorization-code",
            user_id="usr_owner",
        )
        reconnect = await service.start(
            session,
            "org_123",
            SubscriptionOAuthProvider.OPENAI_CODEX,
            user_id="usr_owner",
            credential_name=completed.name,
        )
        replaced = await service.complete(
            session,
            "org_123",
            session_token=reconnect.session_token,
            authorization_response="authorization-code",
            user_id="usr_owner",
        )
        record = await session.get(
            OrganizationCredential,
            completed.id,
        )

    assert started.authorization_url.endswith("openai_codex")
    assert started.user_code == "ABCD-EFGH"
    assert completed.name == "OPENAI_CODEX_OAUTH_TOKEN"
    assert completed.credential_kind == "oauth"
    assert completed.oauth_provider == SubscriptionOAuthProvider.OPENAI_CODEX
    assert replaced.id == completed.id
    assert record is not None
    assert record.ciphertext != "openai_codex-access"
    decrypted = await cipher.decrypt(record.ciphertext, key_name=record.kms_key_name)
    assert (
        deserialize_subscription_oauth_credential(decrypted).provider
        == SubscriptionOAuthProvider.OPENAI_CODEX
    )
    await engine.dispose()


@pytest.mark.asyncio
async def test_oauth_service_connects_another_subscription_per_account() -> None:
    engine, session_factory = await build_database()
    cipher = InsecureTestCredentialCipher()
    fake_client = FakeOAuthClient()
    credentials = OrganizationCredentialService(
        cipher=cipher, key_checker=StaticProviderKeyChecker()
    )
    service = OrganizationCredentialOAuthService(
        cipher=cipher,
        credential_service=credentials,
        oauth_client=fake_client,
    )

    async def connect(email: str | None):
        fake_client.account_email = email
        async with session_factory() as session:
            started = await service.start(
                session,
                "org_123",
                SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE,
                user_id="usr_owner",
            )
            return await service.complete(
                session,
                "org_123",
                session_token=started.session_token,
                authorization_response="authorization-code",
                user_id="usr_owner",
            )

    first = await connect("a@example.test")
    second = await connect("b@example.test")
    again = await connect("a@example.test")
    third = await connect(None)
    async with session_factory() as session:
        await credentials.delete_user_credential(
            session, "org_123", second.name, user_id="usr_owner"
        )
    revived = await connect(None)
    async with session_factory() as session:
        listed = await credentials.list_credentials(
            session, "org_123", user_id="usr_owner"
        )
        record = await session.get(OrganizationCredential, revived.id)

    assert first.name == "ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN"
    assert first.label is None
    assert first.safe_metadata == {"account_email": "a@example.test"}
    assert second.name == "ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN_2"
    assert again.id == first.id
    assert third.name == "ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN_3"
    # A freed name is reused as a new connection at the end of the order.
    assert revived.id == second.id
    # The previous account's email does not carry over to the new connection.
    assert revived.safe_metadata == {}
    assert record is not None and record.deleted_at is None
    # The email is display metadata, never part of the encrypted bundle.
    bundle = json.loads(
        await cipher.decrypt(record.ciphertext, key_name=record.kms_key_name)
    )
    assert "account_email" not in bundle
    assert [(c.name, c.subscription_active) for c in listed] == [
        ("ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN", True),
        ("ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN_2", False),
        ("ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN_3", False),
    ]
    await engine.dispose()


@pytest.mark.asyncio
async def test_oauth_session_names_a_credential_only_when_reconnecting() -> None:
    engine, session_factory = await build_database()
    cipher = InsecureTestCredentialCipher()
    service = OrganizationCredentialOAuthService(
        cipher=cipher,
        credential_service=OrganizationCredentialService(
            cipher=cipher, key_checker=StaticProviderKeyChecker()
        ),
        oauth_client=FakeOAuthClient(),
    )
    async with session_factory() as session:
        added = await service.start(
            session,
            "org_123",
            SubscriptionOAuthProvider.OPENAI_CODEX,
            user_id="usr_owner",
        )
        reconnected = await service.start(
            session,
            "org_123",
            SubscriptionOAuthProvider.OPENAI_CODEX,
            user_id="usr_owner",
            credential_name="OPENAI_CODEX_OAUTH_TOKEN",
        )

    async def state(token: str) -> dict[str, object]:
        return json.loads(await cipher.decrypt(token, key_name=cipher.key_name))

    assert "credential_name" not in await state(added.session_token)
    assert (await state(reconnected.session_token))[
        "credential_name"
    ] == "OPENAI_CODEX_OAUTH_TOKEN"
    await engine.dispose()


@pytest.mark.asyncio
async def test_oauth_reconnect_requires_an_existing_subscription() -> None:
    engine, session_factory = await build_database()
    cipher = InsecureTestCredentialCipher()
    service = OrganizationCredentialOAuthService(
        cipher=cipher,
        credential_service=OrganizationCredentialService(
            cipher=cipher, key_checker=StaticProviderKeyChecker()
        ),
        oauth_client=FakeOAuthClient(),
    )
    async with session_factory() as session:
        started = await service.start(
            session,
            "org_123",
            SubscriptionOAuthProvider.OPENAI_CODEX,
            user_id="usr_owner",
            credential_name="OPENAI_CODEX_OAUTH_TOKEN_9",
        )
        with pytest.raises(OrganizationCredentialNotFoundError):
            await service.complete(
                session,
                "org_123",
                session_token=started.session_token,
                authorization_response="authorization-code",
                user_id="usr_owner",
            )
    await engine.dispose()


@pytest.mark.asyncio
async def test_oauth_service_rejects_invalid_bound_and_expired_sessions() -> None:
    engine, session_factory = await build_database()
    cipher = InsecureTestCredentialCipher()
    service = OrganizationCredentialOAuthService(
        cipher=cipher,
        credential_service=OrganizationCredentialService(
            cipher=cipher, key_checker=StaticProviderKeyChecker()
        ),
        oauth_client=FakeOAuthClient(),
    )
    async with session_factory() as session:
        started = await service.start(
            session,
            "org_123",
            SubscriptionOAuthProvider.OPENAI_CODEX,
            user_id="usr_owner",
        )
        with pytest.raises(ValueError, match="does not match"):
            await service.complete(
                session,
                "org_123",
                session_token=started.session_token,
                authorization_response="authorization-code",
                user_id="usr_admin",
            )
        with pytest.raises(ValueError, match="Invalid subscription"):
            await service.complete(
                session,
                "org_123",
                session_token="not-ciphertext",
                authorization_response="authorization-code",
                user_id="usr_owner",
            )

        plaintext = await cipher.decrypt(
            started.session_token,
            key_name=cipher.key_name,
        )
        state = json.loads(plaintext)
        state["expires_at"] = 0
        expired_token = await cipher.encrypt(json.dumps(state))
        with pytest.raises(ValueError, match="expired"):
            await service.complete(
                session,
                "org_123",
                session_token=expired_token,
                authorization_response="authorization-code",
                user_id="usr_owner",
            )

    await engine.dispose()


@pytest.mark.asyncio
async def test_oauth_service_rejects_malformed_state_and_mismatched_credential() -> (
    None
):
    cipher = InsecureTestCredentialCipher()
    service = OrganizationCredentialOAuthService(
        cipher=cipher,
        credential_service=OrganizationCredentialService(
            cipher=cipher, key_checker=StaticProviderKeyChecker()
        ),
        oauth_client=FakeOAuthClient(),
    )
    malformed_states = [
        [],
        {"version": 2},
        {
            "version": 1,
            "provider": "openai_codex",
            "organization_id": 123,
            "user_id": "usr_owner",
            "expires_at": 1,
            "flow_payload": {},
        },
        {
            "version": 1,
            "provider": "openai_codex",
            "organization_id": "org_123",
            "user_id": "usr_owner",
            "expires_at": "later",
            "flow_payload": {},
        },
        {
            "version": 1,
            "provider": "unsupported",
            "organization_id": "org_123",
            "user_id": "usr_owner",
            "expires_at": 1,
            "flow_payload": {},
        },
    ]
    for state in malformed_states:
        token = await cipher.encrypt(json.dumps(state))
        with pytest.raises(ValueError, match="Invalid subscription"):
            await service._decode_session_token(token)

    class MismatchedOAuthClient(FakeOAuthClient):
        async def complete(
            self,
            provider: SubscriptionOAuthProvider,
            *,
            flow_payload: dict[str, object],
            authorization_response: str,
        ) -> SubscriptionOAuthCredential:
            credential = await super().complete(
                provider,
                flow_payload=flow_payload,
                authorization_response=authorization_response,
            )
            object.__setattr__(credential, "provider", "unsupported")
            return credential

    engine, session_factory = await build_database()
    service = OrganizationCredentialOAuthService(
        cipher=cipher,
        credential_service=OrganizationCredentialService(
            cipher=cipher, key_checker=StaticProviderKeyChecker()
        ),
        oauth_client=MismatchedOAuthClient(),
    )
    async with session_factory() as session:
        started = await service.start(
            session,
            "org_123",
            SubscriptionOAuthProvider.OPENAI_CODEX,
            user_id="usr_owner",
        )
        with pytest.raises(RuntimeError, match="invalid credential"):
            await service.complete(
                session,
                "org_123",
                session_token=started.session_token,
                authorization_response="authorization-code",
                user_id="usr_owner",
            )
    await engine.dispose()


def test_subscription_oauth_credential_serialization_round_trip() -> None:
    credential = subscription_credential(SubscriptionOAuthProvider.OPENAI_CODEX)
    serialized = serialize_subscription_oauth_credential(credential)
    restored = deserialize_subscription_oauth_credential(serialized)

    assert restored == credential
    assert "account-123" in serialized


@pytest.mark.parametrize(
    "value",
    [
        "not-json",
        "[]",
        '{"version":2}',
        '{"version":1,"provider":"openai_codex"}',
        (
            '{"version":1,"provider":"unknown","access_token":"a",'
            '"refresh_token":"r","expires_at":1,"account_id":null}'
        ),
        (
            '{"version":1,"provider":"anthropic","access_token":"a",'
            '"refresh_token":"r","expires_at":1,"account_id":null}'
        ),
    ],
)
def test_subscription_oauth_credential_deserialization_rejects_invalid_values(
    value: str,
) -> None:
    with pytest.raises(ValueError, match="Stored subscription credential is invalid"):
        deserialize_subscription_oauth_credential(value)


@pytest.mark.asyncio
async def test_resolver_does_not_commit_unrelated_caller_changes() -> None:
    engine, factory = await build_database()
    cipher = InsecureTestCredentialCipher()
    credential = subscription_credential(SubscriptionOAuthProvider.OPENAI_CODEX)
    try:
        async with factory() as session:
            await OrganizationCredentialService(
                cipher=cipher, key_checker=StaticProviderKeyChecker()
            ).upsert_oauth_credential(
                session,
                "org_123",
                name="OPENAI_CODEX_OAUTH_TOKEN",
                credential=credential,
                encrypted_value=await cipher.encrypt(
                    serialize_subscription_oauth_credential(credential)
                ),
                user_id="usr_owner",
            )
        async with factory() as session:
            org = await session.get(Organization, "org_123")
            assert org is not None
            org.name = "Must Roll Back"
            resolved = await OrganizationCredentialResolver(
                cipher=cipher,
                oauth_client=FakeOAuthClient(),
            ).resolve_user_oauth(
                session, "usr_owner", SubscriptionOAuthProvider.OPENAI_CODEX
            )
            assert resolved.value == credential.access_token
            await session.rollback()
        async with factory() as session:
            org = await session.get(Organization, "org_123")
            assert org is not None and org.name == "Test Org"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("commit_before_later_failure", [False, True])
async def test_resolver_refreshes_and_persists_oauth_credentials_without_touch(
    commit_before_later_failure: bool,
) -> None:
    engine, session_factory = await build_database()
    cipher = InsecureTestCredentialCipher()
    fake_client = FakeOAuthClient()
    credential_service = OrganizationCredentialService(
        cipher=cipher, key_checker=StaticProviderKeyChecker()
    )
    expired = subscription_credential(
        SubscriptionOAuthProvider.OPENAI_CODEX,
        expired=True,
    )
    async with session_factory() as session:
        stored = await credential_service.upsert_oauth_credential(
            session,
            "org_123",
            name="OPENAI_CODEX_OAUTH_TOKEN",
            credential=expired,
            encrypted_value=await cipher.encrypt(
                serialize_subscription_oauth_credential(expired)
            ),
            user_id="usr_owner",
        )

    resolver = OrganizationCredentialResolver(
        cipher=cipher,
        oauth_client=fake_client,
    )
    async with session_factory() as session:
        if commit_before_later_failure:
            # The runtime route opts in to persisting rotation immediately.
            session.info["organization_credential_refresh_commit"] = session.commit
        resolved = await resolver.resolve_user_oauth(
            session,
            "usr_owner",
            SubscriptionOAuthProvider.OPENAI_CODEX,
            touch_last_used=False,
        )
        if commit_before_later_failure:
            assert not session.in_transaction()
            # A later router failure rolls back but cannot discard rotation.
            await session.rollback()
        else:
            await session.commit()

    async with session_factory() as session:
        record = await session.get(OrganizationCredential, stored.credential.id)
        assert record is not None
        persisted = deserialize_subscription_oauth_credential(
            await cipher.decrypt(record.ciphertext, key_name=record.kms_key_name)
        )
        assert record.last_used_at is None
        assert record.safe_metadata["plan"] == "Pro"

    assert resolved.value == "refreshed-access"
    assert persisted.access_token == "refreshed-access"
    assert fake_client.refreshes == 1

    async with session_factory() as session:
        resolved_again = await resolver.resolve_user_oauth(
            session,
            "usr_owner",
            SubscriptionOAuthProvider.OPENAI_CODEX,
        )
        await session.commit()
    assert resolved_again.value == "refreshed-access"
    assert resolved_again.credential_kind == "oauth"
    assert resolved_again.credential_scope == "user"
    assert resolved_again.owner_user_id == "usr_owner"
    assert resolved_again.oauth_provider == SubscriptionOAuthProvider.OPENAI_CODEX
    assert fake_client.refreshes == 1
    await engine.dispose()


@pytest.mark.asyncio
async def test_resolver_rechecks_oauth_credential_after_acquiring_refresh_lock() -> (
    None
):
    engine, session_factory = await build_database()
    cipher = InsecureTestCredentialCipher()
    fake_client = FakeOAuthClient()
    stale_credential = subscription_credential(
        SubscriptionOAuthProvider.OPENAI_CODEX,
        expired=True,
    )
    current_credential = subscription_credential(
        SubscriptionOAuthProvider.OPENAI_CODEX,
    )

    def record_for(ciphertext: str) -> OrganizationCredential:
        return OrganizationCredential(
            id="cred_racing_refresh",
            organization_id="org_123",
            name="OPENAI_CODEX_OAUTH_TOKEN",
            credential_kind="oauth",
            oauth_provider=SubscriptionOAuthProvider.OPENAI_CODEX.value,
            ciphertext=ciphertext,
            kms_key_name=cipher.key_name,
            value_fingerprint="fingerprint",
            created_by_user_id="usr_owner",
            updated_by_user_id="usr_owner",
            created_at=datetime.now(tz=UTC),
            updated_at=datetime.now(tz=UTC),
            last_used_at=None,
            deleted_at=None,
        )

    stale_serialized = serialize_subscription_oauth_credential(stale_credential)
    stale_record = record_for(await cipher.encrypt(stale_serialized))
    locked_record = record_for(
        await cipher.encrypt(
            serialize_subscription_oauth_credential(current_credential)
        )
    )

    class LockingSession:
        statement: Any = None

        async def scalar(self, statement: Any) -> OrganizationCredential:
            self.statement = statement
            return locked_record

    locking_session = LockingSession()
    resolver = OrganizationCredentialResolver(
        cipher=cipher,
        oauth_client=fake_client,
    )
    value = await resolver._resolved_value(
        cast(AsyncSession, locking_session),
        stale_record,
        stale_serialized,
    )

    assert value == current_credential.access_token
    assert fake_client.refreshes == 0
    assert locking_session.statement is not None
    assert "FOR UPDATE" in str(
        locking_session.statement.compile(dialect=postgresql.dialect())
    )
    await engine.dispose()


@pytest.mark.asyncio
async def test_resolver_reports_missing_user_credential_after_refresh_lock() -> None:
    engine, session_factory = await build_database()
    cipher = InsecureTestCredentialCipher()
    credential = subscription_credential(
        SubscriptionOAuthProvider.OPENAI_CODEX,
        expired=True,
    )
    serialized = serialize_subscription_oauth_credential(credential)
    record = OrganizationCredential(
        id="cred_deleted_during_refresh",
        organization_id=None,
        owner_user_id="usr_owner",
        scope="user",
        name="OPENAI_CODEX_OAUTH_TOKEN",
        credential_kind="oauth",
        oauth_provider=SubscriptionOAuthProvider.OPENAI_CODEX.value,
        ciphertext=await cipher.encrypt(serialized),
        kms_key_name=cipher.key_name,
        value_fingerprint="fingerprint",
        created_by_user_id="usr_owner",
        updated_by_user_id="usr_owner",
        created_at=datetime.now(tz=UTC),
        updated_at=datetime.now(tz=UTC),
        last_used_at=None,
        deleted_at=None,
    )

    class MissingLockSession:
        async def scalar(self, statement: Any) -> None:
            return None

    resolver = OrganizationCredentialResolver(
        cipher=cipher,
        oauth_client=FakeOAuthClient(),
    )
    with pytest.raises(
        OrganizationCredentialNotFoundError,
        match="subscription credential is unavailable for this user",
    ):
        await resolver._resolved_value(
            cast(AsyncSession, MissingLockSession()),
            record,
            serialized,
        )
    await engine.dispose()


@pytest.mark.asyncio
async def test_resolver_requires_oauth_client_and_matching_metadata() -> None:
    engine, session_factory = await build_database()
    cipher = InsecureTestCredentialCipher()
    credential = subscription_credential(SubscriptionOAuthProvider.OPENAI_CODEX)
    service = OrganizationCredentialService(
        cipher=cipher, key_checker=StaticProviderKeyChecker()
    )
    async with session_factory() as session:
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

    resolver = OrganizationCredentialResolver(cipher=cipher)
    async with session_factory() as session:
        with pytest.raises(RuntimeError, match="refresh is not configured"):
            await resolver.resolve_user_oauth(
                session, "usr_owner", SubscriptionOAuthProvider.OPENAI_CODEX
            )

    async with session_factory() as session:
        record = await session.get(OrganizationCredential, stored.credential.id)
        assert record is not None
        record.oauth_provider = "unsupported"
        await session.commit()

    resolver = OrganizationCredentialResolver(
        cipher=cipher,
        oauth_client=FakeOAuthClient(),
    )
    async with session_factory() as session:
        with pytest.raises(OrganizationCredentialNotFoundError):
            await resolver.resolve_user_oauth(
                session, "usr_owner", SubscriptionOAuthProvider.OPENAI_CODEX
            )
    await engine.dispose()


@pytest.mark.asyncio
async def test_resolver_sticks_to_one_subscription_until_it_is_exhausted() -> None:
    engine, factory = await build_database()
    cipher = InsecureTestCredentialCipher()
    credentials = OrganizationCredentialService(
        cipher=cipher, key_checker=StaticProviderKeyChecker()
    )
    resolver = OrganizationCredentialResolver(
        cipher=cipher, oauth_client=FakeOAuthClient()
    )
    provider = SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE
    now = datetime.now(tz=UTC)
    ids: list[str] = []
    try:
        for index in range(3):
            credential = replace(
                subscription_credential(provider),
                access_token=f"access-{index}",
                account_email=f"user{index}@example.test",
            )
            async with factory() as session:
                stored = await credentials.upsert_oauth_credential(
                    session,
                    "org_123",
                    name="ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN",
                    credential=credential,
                    encrypted_value=await cipher.encrypt(
                        serialize_subscription_oauth_credential(credential)
                    ),
                    user_id="usr_owner",
                )
                record = await session.get(OrganizationCredential, stored.credential.id)
                assert record is not None
                record.created_at = now + timedelta(seconds=index)
                await session.commit()
                ids.append(stored.credential.id)

        async def resolve() -> str | None:
            async with factory() as session:
                resolved = await resolver.resolve_user_oauth(
                    session, "usr_owner", provider
                )
                await session.commit()
                return resolved.credential_id

        async def hold(credential_id: str | None, *, hours: float = 5):
            async with factory() as session:
                return await credentials.mark_user_oauth_unavailable(
                    session,
                    user_id="usr_owner",
                    provider=provider,
                    until=datetime.now(tz=UTC) + timedelta(hours=hours),
                    reason="usage limit",
                    credential_id=credential_id,
                )

        async def expire_hold(credential_id: str) -> None:
            async with factory() as session:
                record = await session.get(OrganizationCredential, credential_id)
                assert record is not None
                record.unavailable_until = datetime.now(tz=UTC) - timedelta(seconds=1)
                await session.commit()

        # The first connection serves every call until it runs out.
        assert [await resolve() for _ in range(3)] == [ids[0]] * 3
        held = await hold(ids[0])
        assert held.updated and held.next_available
        # Legacy routing reports do not identify the exhausted credential;
        # repeating the report extends the existing hold, not the next sub.
        held_again = await hold(None)
        assert held_again.updated and held_again.next_available
        assert [await resolve() for _ in range(3)] == [ids[1]] * 3
        async with factory() as session:
            records = await live_user_subscriptions(
                session, user_id="usr_owner", provider=provider
            )
        assert records[0].unavailable_reason == "usage limit"
        assert records[1].unavailable_reason is None
        # A reset does not move routing back: the active one stays active.
        await expire_hold(ids[0])
        assert await resolve() == ids[1]
        # Without a credential id the active subscription is the one held.
        held = await hold(None)
        assert held.updated and held.next_available
        assert await resolve() == ids[2]
        # Exhausting the last one wraps to the first, which has reset.
        await hold(ids[2])
        assert await resolve() == ids[0]
        # With every subscription held, the earliest reset is reported.
        held = await hold(ids[0], hours=1)
        assert held.updated and not held.next_available
        async with factory() as session:
            resolved = await resolver.resolve_user_oauth(session, "usr_owner", provider)
        assert resolved.value == ""
        assert resolved.credential_id is None
        assert resolved.unavailable_until is not None
        assert resolved.unavailable_until < datetime.now(tz=UTC) + timedelta(hours=2)
        assert not (await hold("cred_unknown")).updated
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_auto_redeem_resets_is_a_chatgpt_and_claude_code_setting() -> None:
    engine, factory = await build_database()
    cipher = InsecureTestCredentialCipher()
    credentials = OrganizationCredentialService(
        cipher=cipher, key_checker=StaticProviderKeyChecker()
    )
    try:
        async with factory() as session:
            for provider in SubscriptionOAuthProvider:
                credential = subscription_credential(provider)
                await credentials.upsert_oauth_credential(
                    session,
                    "org_123",
                    name=f"{provider.value.upper()}_OAUTH_TOKEN",
                    credential=credential,
                    encrypted_value=await cipher.encrypt(
                        serialize_subscription_oauth_credential(credential)
                    ),
                    user_id="usr_owner",
                )
            enabled = await credentials.set_auto_redeem_resets(
                session,
                "org_123",
                "OPENAI_CODEX_OAUTH_TOKEN",
                user_id="usr_owner",
                enabled=True,
            )
            assert enabled.auto_redeem_resets is True
            assert enabled.subscription_active is True
            claude = await credentials.set_auto_redeem_resets(
                session,
                "org_123",
                "ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN",
                user_id="usr_owner",
                enabled=True,
            )
            assert claude.auto_redeem_resets is True
            with pytest.raises(ValueError):
                await credentials.set_auto_redeem_resets(
                    session,
                    "org_123",
                    "META_MUSE_OAUTH_TOKEN",
                    user_id="usr_owner",
                    enabled=True,
                )
            with pytest.raises(OrganizationCredentialNotFoundError):
                await credentials.set_auto_redeem_resets(
                    session,
                    "org_123",
                    "OPENAI_CODEX_OAUTH_TOKEN",
                    user_id="usr_admin",
                    enabled=True,
                )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_reconnecting_another_account_clears_the_previous_hold() -> None:
    engine, factory = await build_database()
    cipher = InsecureTestCredentialCipher()
    credentials = OrganizationCredentialService(
        cipher=cipher, key_checker=StaticProviderKeyChecker()
    )
    provider = SubscriptionOAuthProvider.OPENAI_CODEX
    name = "OPENAI_CODEX_OAUTH_TOKEN"
    try:

        async def connect(email: str, *, reconnect: bool) -> None:
            credential = replace(subscription_credential(provider), account_email=email)
            async with factory() as session:
                await credentials.upsert_oauth_credential(
                    session,
                    "org_123",
                    name=name,
                    credential=credential,
                    encrypted_value=await cipher.encrypt(
                        serialize_subscription_oauth_credential(credential)
                    ),
                    user_id="usr_owner",
                    reconnect_name=name if reconnect else None,
                )

        async def hold_and_enable() -> None:
            async with factory() as session:
                await credentials.set_auto_redeem_resets(
                    session, "org_123", name, user_id="usr_owner", enabled=True
                )
                await credentials.mark_user_oauth_unavailable(
                    session,
                    user_id="usr_owner",
                    provider=provider,
                    until=datetime.now(tz=UTC) + timedelta(days=3),
                    reason="weekly limit",
                )

        async def state() -> tuple[bool, bool]:
            async with factory() as session:
                (record,) = await live_user_subscriptions(
                    session, user_id="usr_owner", provider=provider
                )
                return record.unavailable_until is not None, record.auto_redeem_resets

        await connect("a@example.test", reconnect=False)
        await hold_and_enable()
        # The same account keeps its hold and setting.
        await connect("a@example.test", reconnect=True)
        assert await state() == (True, True)
        await connect("b@example.test", reconnect=True)
        assert await state() == (False, False)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_subscriptions_take_a_user_chosen_name() -> None:
    engine, factory = await build_database()
    cipher = InsecureTestCredentialCipher()
    credentials = OrganizationCredentialService(
        cipher=cipher, key_checker=StaticProviderKeyChecker()
    )
    provider = SubscriptionOAuthProvider.OPENAI_CODEX
    name = "OPENAI_CODEX_OAUTH_TOKEN"
    credential = replace(
        subscription_credential(provider), account_email="a@example.test"
    )

    async def connect():
        async with factory() as session:
            return await credentials.upsert_oauth_credential(
                session,
                "org_123",
                name=name,
                credential=credential,
                encrypted_value=await cipher.encrypt(
                    serialize_subscription_oauth_credential(credential)
                ),
                user_id="usr_owner",
            )

    async def rename(label: str | None, user_id: str = "usr_owner"):
        async with factory() as session:
            return await credentials.rename_user_subscription(
                session, "org_123", name, user_id=user_id, label=label
            )

    try:
        await connect()
        renamed = await rename("  Work Pro  ")
        assert renamed.label == "Work Pro"
        assert renamed.safe_metadata == {"account_email": "a@example.test"}
        assert renamed.subscription_active is True
        with pytest.raises(ValueError):
            await rename("x" * 121)
        with pytest.raises(OrganizationCredentialNotFoundError):
            await rename("Mine", user_id="usr_admin")
        # Signing in again to the same account keeps the name.
        again = await connect()
        assert again.created is False
        assert again.credential.label == "Work Pro"
        assert (await rename(" ")).label is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_later_report_never_shortens_a_hold() -> None:
    engine, factory = await build_database()
    cipher = InsecureTestCredentialCipher()
    credentials = OrganizationCredentialService(
        cipher=cipher, key_checker=StaticProviderKeyChecker()
    )
    provider = SubscriptionOAuthProvider.OPENAI_CODEX
    credential = subscription_credential(provider)
    try:
        async with factory() as session:
            stored = await credentials.upsert_oauth_credential(
                session,
                "org_123",
                name="OPENAI_CODEX_OAUTH_TOKEN",
                credential=credential,
                encrypted_value=await cipher.encrypt(
                    serialize_subscription_oauth_credential(credential)
                ),
                user_id="usr_owner",
            )
        weekly = datetime.now(tz=UTC) + timedelta(days=3)

        async def hold(until: datetime, reason: str) -> None:
            async with factory() as session:
                held = await credentials.mark_user_oauth_unavailable(
                    session,
                    user_id="usr_owner",
                    provider=provider,
                    until=until,
                    reason=reason,
                    credential_id=stored.credential.id,
                )
                assert held.updated

        async def current() -> tuple[datetime | None, str | None]:
            async with factory() as session:
                record = await session.get(OrganizationCredential, stored.credential.id)
                assert record is not None
                until = record.unavailable_until
                if until is not None and until.tzinfo is None:
                    until = until.replace(tzinfo=UTC)
                return until, record.unavailable_reason

        await hold(weekly, "weekly limit")
        await hold(datetime.now(tz=UTC) + timedelta(hours=1), "five hour limit")
        assert await current() == (weekly, "weekly limit")
        later = weekly + timedelta(hours=1)
        await hold(later, "later limit")
        assert await current() == (later, "later limit")
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_one_email_connects_each_workspace_separately() -> None:
    engine, factory = await build_database()
    cipher = InsecureTestCredentialCipher()
    credentials = OrganizationCredentialService(
        cipher=cipher, key_checker=StaticProviderKeyChecker()
    )
    provider = SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE
    name = "ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN"
    try:

        async def connect(
            workspace: str | None, workspace_name: str | None, plan: str = "Team"
        ) -> None:
            credential = replace(
                subscription_credential(provider),
                account_email="ben@example.test",
                plan=plan,
                workspace_id=workspace,
                workspace_name=workspace_name,
            )
            async with factory() as session:
                await credentials.upsert_oauth_credential(
                    session,
                    "org_123",
                    name=name,
                    credential=credential,
                    encrypted_value=await cipher.encrypt(
                        serialize_subscription_oauth_credential(credential)
                    ),
                    user_id="usr_owner",
                )

        async def workspaces() -> list[str | None]:
            async with factory() as session:
                records = await live_user_subscriptions(
                    session, user_id="usr_owner", provider=provider
                )
                return sorted(
                    str(record.safe_metadata.get("workspace_name")) for record in records
                )

        # A connection saved before workspaces were recorded matches by email
        # when both are personal: a Team sign-in leaves an older Max connection
        # alone, and a personal sign-in takes it over.
        # Ultra, which a usage read may store, still counts as personal.
        await connect(None, None, plan="Ultra")
        await connect("org-a", "Mupt")
        assert await workspaces() == ["Mupt", "None"]
        # Claude may name the same personal plan differently now (Ultra).
        await connect("org-me", "Personal", plan="Ultra")
        assert await workspaces() == ["Mupt", "Personal"]
        # Another workspace on the same email is its own subscription.
        await connect("org-b", "Acme")
        assert await workspaces() == ["Acme", "Mupt", "Personal"]
        # Signing in to a workspace again replaces only that one.
        await connect("org-a", "Mupt Renamed")
        assert await workspaces() == ["Acme", "Mupt Renamed", "Personal"]
        # A sign-in whose workspace could not be read never takes over one
        # that knows its own; it is added instead.
        await connect(None, None)
        assert await workspaces() == ["Acme", "Mupt Renamed", "None", "Personal"]
        # A new connection reusing a disconnected one's name does not inherit
        # its workspace.
        async with factory() as session:
            records = await live_user_subscriptions(
                session, user_id="usr_owner", provider=provider
            )
            for record in records:
                record.deleted_at = datetime.now(tz=UTC)
            await session.commit()
        await connect(None, None)
        assert await workspaces() == ["None"]
    finally:
        await engine.dispose()



@pytest.mark.asyncio
async def test_a_usage_reading_updates_the_plan_label() -> None:
    engine, factory = await build_database()
    cipher = InsecureTestCredentialCipher()
    credentials = OrganizationCredentialService(
        cipher=cipher, key_checker=StaticProviderKeyChecker()
    )
    provider = SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE
    name = "ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN"
    credential = replace(
        subscription_credential(provider), account_email="ben@example.test", plan="Max"
    )
    try:
        async with factory() as session:
            await credentials.upsert_oauth_credential(
                session,
                "org_123",
                name=name,
                credential=credential,
                encrypted_value=await cipher.encrypt(
                    serialize_subscription_oauth_credential(credential)
                ),
                user_id="usr_owner",
            )
        async with factory() as session:
            (record,) = await live_user_subscriptions(
                session, user_id="usr_owner", provider=provider
            )
            resets_at = datetime.now(tz=UTC) + timedelta(days=2)
            assert await credentials.record_user_oauth_usage(
                session,
                user_id="usr_owner",
                credential_id=record.id,
                utilization=0.1,
                resets_at=resets_at,
                windows=(
                    SubscriptionUsageWindow(
                        model_family=None,
                        minutes=7 * 24 * 60,
                        utilization=0.1,
                        resets_at=resets_at,
                    ),
                ),
                account={"plan": "Ultra", "workspace_id": "org-me"},
            )
        async with factory() as session:
            (record,) = await live_user_subscriptions(
                session, user_id="usr_owner", provider=provider
            )
            assert record.safe_metadata["plan"] == "Ultra"
            assert record.safe_metadata["workspace_id"] == "org-me"
            assert record.safe_metadata["account_email"] == "ben@example.test"
            assert record.safe_metadata["usage_utilization"] == "0.1000"
    finally:
        await engine.dispose()
