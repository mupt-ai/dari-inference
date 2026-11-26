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
    SubscriptionAccountConnectedError,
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
    LocalSubscription,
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
from credential_test_support import StaticProviderKeyChecker, hold_subscription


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
    with pytest.raises(SubscriptionAccountConnectedError):
        await connect("a@example.test")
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
async def test_resolver_refreshes_and_persists_oauth_credentials_without_touch() -> (
    None
):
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

    async def access() -> str:
        async with session_factory() as session:
            record = await session.get(OrganizationCredential, stored.credential.id)
            assert record is not None
            token, _ = await resolver.subscription_access(session, record)
            await session.commit()
            return token

    assert await access() == "refreshed-access"
    async with session_factory() as session:
        record = await session.get(OrganizationCredential, stored.credential.id)
        assert record is not None
        persisted = deserialize_subscription_oauth_credential(
            await cipher.decrypt(record.ciphertext, key_name=record.kms_key_name)
        )
        assert record.last_used_at is None
        assert record.safe_metadata["plan"] == "Pro"
    assert persisted.access_token == "refreshed-access"
    # A fresh token is served as stored, without another refresh.
    assert await access() == "refreshed-access"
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
        record = await session.get(OrganizationCredential, stored.credential.id)
        assert record is not None
        with pytest.raises(RuntimeError, match="refresh is not configured"):
            await resolver.subscription_access(session, record)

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
        record = await session.get(OrganizationCredential, stored.credential.id)
        assert record is not None
        with pytest.raises(ValueError, match="does not match its metadata"):
            await resolver.subscription_access(session, record)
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
                await hold_subscription(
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
                    str(record.safe_metadata.get("workspace_name"))
                    for record in records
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


@pytest.mark.asyncio
async def test_an_account_already_on_dari_is_refused_until_it_is_reconnected() -> None:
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
    provider = SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE

    async def connect(email: str, reconnect: str | None = None):
        fake_client.account_email = email
        async with session_factory() as session:
            started = await service.start(
                session,
                "org_123",
                provider,
                user_id="usr_owner",
                credential_name=reconnect,
            )
            return await service.complete(
                session,
                "org_123",
                session_token=started.session_token,
                authorization_response="authorization-code",
                user_id="usr_owner",
            )

    try:
        first = await connect("a@example.test")
        with pytest.raises(
            SubscriptionAccountConnectedError,
            match=r"already connected on Dari as ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN\. "
            r"Reconnect that plan with `dari accounts subscription connect --reconnect ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN`",
        ):
            await connect("a@example.test")
        # Reconnecting the plan to the account it holds replaces its tokens in place.
        assert (await connect("a@example.test", reconnect=first.name)).id == first.id
        second = await connect("b@example.test")
        # Moving the second plan onto the first plan's account is a second copy.
        with pytest.raises(SubscriptionAccountConnectedError):
            await connect("a@example.test", reconnect=second.name)
        async with session_factory() as session:
            listed = await live_user_subscriptions(
                session, user_id="usr_owner", provider=provider
            )
        assert [c.safe_metadata.get("account_email") for c in listed] == [
            "a@example.test",
            "b@example.test",
        ]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_an_account_on_one_of_the_users_computers_is_refused_on_dari() -> None:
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
    provider = SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE
    connected_at = datetime.now(tz=UTC)

    async def connect(email: str, moving_from: str | None = None):
        fake_client.account_email = email
        async with session_factory() as session:
            started = await service.start(
                session,
                "org_123",
                provider,
                user_id="usr_owner",
                moving_from=moving_from,
            )
            return await service.complete(
                session,
                "org_123",
                session_token=started.session_token,
                authorization_response="authorization-code",
                user_id="usr_owner",
            )

    try:
        async with session_factory() as session:
            session.add_all(
                [
                    LocalSubscription(
                        id="lsub_owner",
                        organization_id="org_123",
                        owner_user_id="usr_owner",
                        gateway_id="gw_laptop",
                        gateway_name="Laptop",
                        local_id="owner-plan",
                        provider=provider.value,
                        account_email="a@example.test",
                        connected_at=connected_at,
                        updated_at=connected_at,
                    ),
                    LocalSubscription(
                        id="lsub_admin",
                        organization_id="org_123",
                        owner_user_id="usr_admin",
                        gateway_id="gw_desk",
                        gateway_name="Desk",
                        local_id="admin-plan",
                        provider=provider.value,
                        account_email="c@example.test",
                        connected_at=connected_at,
                        updated_at=connected_at,
                    ),
                    # A computer silent for over a day no longer holds its accounts.
                    LocalSubscription(
                        id="lsub_gone",
                        organization_id="org_123",
                        owner_user_id="usr_owner",
                        gateway_id="gw_gone",
                        gateway_name="Old Laptop",
                        local_id="gone-plan",
                        provider=provider.value,
                        account_email="b@example.test",
                        connected_at=connected_at - timedelta(days=3),
                        updated_at=connected_at - timedelta(days=2),
                    ),
                ]
            )
            await session.commit()
        # Emails match case-insensitively; the message names the computer.
        with pytest.raises(
            SubscriptionAccountConnectedError,
            match=r"already connected on Laptop\. Move it to Dari there with `dari accounts subscription move`",
        ):
            await connect("A@example.test")
        # Another user's computer does not hold this user's account.
        connected = await connect("c@example.test")
        assert connected.name == "ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN"
        assert (
            await connect("b@example.test")
        ).name == "ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN_2"
        # Moving the laptop's plan to Dari signs its account in here; naming
        # another plan does not.
        with pytest.raises(SubscriptionAccountConnectedError):
            await connect("a@example.test", moving_from="admin-plan")
        moved = await connect("a@example.test", moving_from="owner-plan")
        assert moved.name == "ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN_3"
    finally:
        await engine.dispose()
