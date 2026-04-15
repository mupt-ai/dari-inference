from __future__ import annotations

from datetime import UTC, datetime
import json

import pytest
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from agent_host.application import (
    ExecutionBackendService,
    OrganizationPermissionError,
)
from agent_host.contracts import (
    CreateExecutionBackendRequest,
    E2BExecutionBackendConfig,
)
from agent_host.db import (
    ExecutionBackend,
    Organization,
    OrganizationMembership,
    User,
    metadata,
)
from agent_host.domain import (
    ExecutionBackendProvider,
    ExecutionBackendStatus,
    OrganizationRole,
)
from agent_host.execution import InsecureTestCredentialCipher


class FakeExecutionBackendControlPlane:
    def __init__(self) -> None:
        self.created_requests: list[tuple[str, CreateExecutionBackendRequest]] = []

    async def validate_create_request(
        self,
        organization_id: str,
        request: CreateExecutionBackendRequest,
    ) -> None:
        self.created_requests.append((organization_id, request))

    def validate_publish_selection(self, *, provider) -> None:  # noqa: ANN001
        del provider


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
async def test_execution_backend_service_creates_lists_gets_and_soft_deletes_backends() -> (
    None
):
    session, engine = await build_session()
    await seed_org(session)
    control_plane = FakeExecutionBackendControlPlane()
    service = ExecutionBackendService(
        cipher=InsecureTestCredentialCipher(),
        control_plane=control_plane,
    )

    created = await service.create_execution_backend(
        session,
        "org_123",
        CreateExecutionBackendRequest(
            name="Primary E2B",
            provider=ExecutionBackendProvider.E2B,
            config=E2BExecutionBackendConfig(api_key_credential_name="E2B_DEV_API_KEY"),
        ),
        user_id="usr_owner",
    )
    listed = await service.list_execution_backends(
        session,
        "org_123",
        user_id="usr_owner",
    )
    fetched = await service.get_execution_backend(
        session,
        "org_123",
        created.id,
        user_id="usr_owner",
    )
    stored = await session.get(ExecutionBackend, created.id)
    deleted = await service.delete_execution_backend(
        session,
        "org_123",
        created.id,
        user_id="usr_owner",
    )
    relisted = await service.list_execution_backends(
        session,
        "org_123",
        user_id="usr_owner",
    )

    assert len(control_plane.created_requests) == 1
    assert control_plane.created_requests[0][0] == "org_123"
    assert created.provider.value == "e2b"
    assert created.status is ExecutionBackendStatus.READY
    assert [item.id for item in listed] == [created.id]
    assert fetched.id == created.id
    assert stored is not None
    plaintext_config = await InsecureTestCredentialCipher().decrypt(
        stored.ciphertext,
        key_name=stored.kms_key_name,
    )
    assert json.loads(plaintext_config) == {
        "api_key_credential_name": "E2B_DEV_API_KEY"
    }
    assert stored.config_fingerprint
    assert deleted.deleted_at is not None
    assert relisted == []

    await session.close()
    await engine.dispose()


@pytest.mark.asyncio
async def test_execution_backend_service_rejects_non_admin_members() -> None:
    session, engine = await build_session()
    await seed_org(session)
    service = ExecutionBackendService(
        cipher=InsecureTestCredentialCipher(),
        control_plane=FakeExecutionBackendControlPlane(),
    )

    with pytest.raises(OrganizationPermissionError):
        await service.list_execution_backends(
            session,
            "org_123",
            user_id="usr_member",
        )

    with pytest.raises(OrganizationPermissionError):
        await service.create_execution_backend(
            session,
            "org_123",
            CreateExecutionBackendRequest(
                name="Primary E2B",
                provider=ExecutionBackendProvider.E2B,
                config=E2BExecutionBackendConfig(
                    api_key_credential_name="E2B_DEV_API_KEY"
                ),
            ),
            user_id="usr_member",
        )

    await session.close()
    await engine.dispose()
