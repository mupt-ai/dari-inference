from __future__ import annotations

from datetime import UTC, datetime
import hashlib
import json
import sys
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from agent_host.application import (
    ExecutionBackendValidationError,
    OrganizationCredentialNotFoundError,
)
from agent_host.contracts import (
    CreateExecutionBackendRequest,
    E2BExecutionBackendConfig,
)
from agent_host.db import (
    ExecutionBackend,
    Organization,
    OrganizationCredential,
    User,
    metadata,
)
from agent_host.domain import ExecutionBackendProvider, ExecutionBackendStatus
from agent_host.execution import (
    DefaultExecutionBackendControlPlane,
    ExecutionBackendResolver,
    InsecureTestCredentialCipher,
    OrganizationCredentialResolver,
    ResolvedE2BExecutionBackendConfig,
)


async def _build_session_factory() -> tuple[
    async_sessionmaker[AsyncSession],
    AsyncEngine,
]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    return async_sessionmaker(engine, expire_on_commit=False), engine


async def _seed_org(session: AsyncSession) -> None:
    now = datetime.now(tz=UTC)
    session.add_all(
        [
            User(
                id="usr_123",
                supabase_user_id="sup_123",
                email="user@example.test",
                display_name="User",
                created_at=now,
            ),
            Organization(
                id="org_123",
                name="Test Org",
                slug="test-org",
                created_by_user_id="usr_123",
                created_at=now,
            ),
        ]
    )
    await session.commit()


async def _seed_credential(
    session: AsyncSession,
    *,
    name: str,
    value: str,
) -> OrganizationCredential:
    cipher = InsecureTestCredentialCipher()
    now = datetime.now(tz=UTC)
    record = OrganizationCredential(
        id=f"cred_{name.lower()}",
        organization_id="org_123",
        name=name,
        ciphertext=await cipher.encrypt(value),
        kms_key_name=cipher.key_name,
        value_fingerprint=hashlib.sha256(value.encode("utf-8")).hexdigest(),
        created_by_user_id="usr_123",
        updated_by_user_id="usr_123",
        created_at=now,
        updated_at=now,
        last_used_at=None,
        deleted_at=None,
    )
    session.add(record)
    await session.commit()
    return record


async def _seed_execution_backend(
    session: AsyncSession,
    *,
    config: dict[str, str],
    execution_backend_id: str = "execb_123",
) -> ExecutionBackend:
    cipher = InsecureTestCredentialCipher()
    now = datetime.now(tz=UTC)
    plaintext = json.dumps(config, separators=(",", ":"), sort_keys=True)
    record = ExecutionBackend(
        id=execution_backend_id,
        organization_id="org_123",
        name="Primary E2B",
        provider=ExecutionBackendProvider.E2B,
        status=ExecutionBackendStatus.READY,
        status_reason=None,
        ciphertext=await cipher.encrypt(plaintext),
        kms_key_name=cipher.key_name,
        config_fingerprint=hashlib.sha256(plaintext.encode("utf-8")).hexdigest(),
        created_by_user_id="usr_123",
        updated_by_user_id="usr_123",
        created_at=now,
        updated_at=now,
        last_validated_at=now,
        last_used_at=None,
        deleted_at=None,
    )
    session.add(record)
    await session.commit()
    return record


@pytest.mark.asyncio
async def test_organization_credential_resolver_resolve_many_is_atomic_for_last_used_at() -> (
    None
):
    session_factory, engine = await _build_session_factory()
    async with session_factory() as session:
        await _seed_org(session)
        await _seed_credential(session, name="OPENAI_API_KEY", value="sk-test")

    resolver = OrganizationCredentialResolver(
        session_factory,
        cipher=InsecureTestCredentialCipher(),
    )

    with pytest.raises(
        OrganizationCredentialNotFoundError,
        match="Missing credentials for this organization: MISSING_KEY",
    ):
        await resolver.resolve_many(
            "org_123",
            ["OPENAI_API_KEY", "MISSING_KEY"],
        )

    async with session_factory() as session:
        stored = await session.get(
            OrganizationCredential,
            "cred_openai_api_key",
        )

    assert stored is not None
    assert stored.last_used_at is None
    await engine.dispose()


@pytest.mark.asyncio
async def test_default_execution_backend_control_plane_validates_reference_without_touching_last_used(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session_factory, engine = await _build_session_factory()
    async with session_factory() as session:
        await _seed_org(session)
        await _seed_credential(session, name="E2B_DEV_API_KEY", value="e2b_api_123")

    list_calls: list[tuple[tuple[object, ...], dict[str, object]]] = []
    next_items_calls = 0

    class FakeSandbox:
        @classmethod
        def list(cls, *args, **kwargs):  # noqa: ANN002, ANN003
            list_calls.append((args, kwargs))

            class FakePaginator:
                def next_items(self_nonlocal):  # noqa: ANN001
                    nonlocal next_items_calls
                    next_items_calls += 1
                    return []

            return FakePaginator()

    monkeypatch.setitem(sys.modules, "e2b", SimpleNamespace(Sandbox=FakeSandbox))

    credential_resolver = OrganizationCredentialResolver(
        session_factory,
        cipher=InsecureTestCredentialCipher(),
    )
    control_plane = DefaultExecutionBackendControlPlane(
        credential_resolver=credential_resolver,
        e2b_template=None,
    )

    await control_plane.validate_create_request(
        "org_123",
        CreateExecutionBackendRequest(
            name="Primary E2B",
            provider=ExecutionBackendProvider.E2B,
            config=E2BExecutionBackendConfig(api_key_credential_name="E2B_DEV_API_KEY"),
        ),
    )

    async with session_factory() as session:
        stored = await session.get(OrganizationCredential, "cred_e2b_dev_api_key")

    assert stored is not None
    assert stored.last_used_at is None
    assert list_calls == [((), {"limit": 1, "api_key": "e2b_api_123"})]
    assert next_items_calls == 1
    await engine.dispose()


@pytest.mark.asyncio
async def test_default_execution_backend_control_plane_maps_provider_auth_failures_to_validation_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session_factory, engine = await _build_session_factory()
    async with session_factory() as session:
        await _seed_org(session)
        await _seed_credential(session, name="E2B_DEV_API_KEY", value="bad-key")

    class FakeAuthenticationException(Exception):
        pass

    class FakeRateLimitException(Exception):
        pass

    class FakeTimeoutException(Exception):
        pass

    class FakeSandbox:
        @classmethod
        def list(cls, *args, **kwargs):  # noqa: ANN002, ANN003
            class FakePaginator:
                def next_items(self_nonlocal):  # noqa: ANN001
                    from e2b.exceptions import AuthenticationException

                    raise AuthenticationException("401: Unauthorized")

            return FakePaginator()

    monkeypatch.setitem(sys.modules, "e2b", SimpleNamespace(Sandbox=FakeSandbox))
    monkeypatch.setitem(
        sys.modules,
        "e2b.exceptions",
        SimpleNamespace(
            AuthenticationException=FakeAuthenticationException,
            RateLimitException=FakeRateLimitException,
            TimeoutException=FakeTimeoutException,
        ),
    )

    control_plane = DefaultExecutionBackendControlPlane(
        credential_resolver=OrganizationCredentialResolver(
            session_factory,
            cipher=InsecureTestCredentialCipher(),
        ),
        e2b_template=None,
    )

    with pytest.raises(
        ExecutionBackendValidationError,
        match="E2B rejected the referenced credential",
    ):
        await control_plane.validate_create_request(
            "org_123",
            CreateExecutionBackendRequest(
                name="Primary E2B",
                provider=ExecutionBackendProvider.E2B,
                config=E2BExecutionBackendConfig(
                    api_key_credential_name="E2B_DEV_API_KEY"
                ),
            ),
        )

    await engine.dispose()


@pytest.mark.asyncio
async def test_execution_backend_resolver_uses_rotated_credential_without_rewriting_backend() -> (
    None
):
    session_factory, engine = await _build_session_factory()
    async with session_factory() as session:
        await _seed_org(session)
        await _seed_credential(session, name="E2B_DEV_API_KEY", value="first-key")
        await _seed_execution_backend(
            session,
            config={"api_key_credential_name": "E2B_DEV_API_KEY"},
        )

    credential_resolver = OrganizationCredentialResolver(
        session_factory,
        cipher=InsecureTestCredentialCipher(),
    )
    resolver = ExecutionBackendResolver(
        session_factory,
        cipher=InsecureTestCredentialCipher(),
        credential_resolver=credential_resolver,
    )

    first = await resolver.resolve_backend("execb_123")

    async with session_factory() as session:
        stored_backend = await session.get(ExecutionBackend, "execb_123")
        stored_credential = await session.get(
            OrganizationCredential,
            "cred_e2b_dev_api_key",
        )
        assert stored_backend is not None
        assert stored_credential is not None
        original_ciphertext = stored_backend.ciphertext
        original_fingerprint = stored_backend.config_fingerprint

        cipher = InsecureTestCredentialCipher()
        rotated_value = "second-key"
        stored_credential.ciphertext = await cipher.encrypt(rotated_value)
        stored_credential.kms_key_name = cipher.key_name
        stored_credential.value_fingerprint = hashlib.sha256(
            rotated_value.encode("utf-8")
        ).hexdigest()
        stored_credential.updated_at = datetime.now(tz=UTC)
        stored_credential.last_used_at = None
        await session.commit()

    second = await resolver.resolve_backend("execb_123")

    async with session_factory() as session:
        reloaded_backend = await session.get(ExecutionBackend, "execb_123")
        reloaded_credential = await session.get(
            OrganizationCredential,
            "cred_e2b_dev_api_key",
        )

    assert isinstance(first.config, ResolvedE2BExecutionBackendConfig)
    assert first.config.api_key == "first-key"
    assert isinstance(second.config, ResolvedE2BExecutionBackendConfig)
    assert second.config.api_key == "second-key"
    assert reloaded_backend is not None
    assert reloaded_backend.ciphertext == original_ciphertext
    assert reloaded_backend.config_fingerprint == original_fingerprint
    assert reloaded_backend.last_used_at is not None
    assert reloaded_credential is not None
    assert reloaded_credential.last_used_at is not None
    await engine.dispose()


@pytest.mark.asyncio
async def test_execution_backend_resolver_supports_legacy_inline_backend_config() -> (
    None
):
    session_factory, engine = await _build_session_factory()
    async with session_factory() as session:
        await _seed_org(session)
        await _seed_execution_backend(
            session,
            config={"api_key": "legacy-inline-key"},
        )

    resolver = ExecutionBackendResolver(
        session_factory,
        cipher=InsecureTestCredentialCipher(),
        credential_resolver=OrganizationCredentialResolver(
            session_factory,
            cipher=InsecureTestCredentialCipher(),
        ),
    )

    resolved = await resolver.resolve_backend("execb_123")

    async with session_factory() as session:
        stored_backend = await session.get(ExecutionBackend, "execb_123")

    assert isinstance(resolved.config, ResolvedE2BExecutionBackendConfig)
    assert resolved.config.api_key == "legacy-inline-key"
    assert stored_backend is not None
    assert stored_backend.last_used_at is not None
    await engine.dispose()
