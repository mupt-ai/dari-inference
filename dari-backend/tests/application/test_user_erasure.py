from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from agent_host.application import UserErasureService
from agent_host.db import (
    ModelRouter,
    Organization,
    OrganizationApiKey,
    OrganizationCredential,
    OrganizationInvitation,
    OrganizationMembership,
    RoutingRequest,
    User,
    metadata,
)
from agent_host.domain import OrganizationApiKeyKind, OrganizationRole
from agent_host.execution import InMemoryObjectStore

NOW = datetime(2026, 10, 26, tzinfo=UTC)
BUCKET = "routing-logs"


async def _session_factory() -> async_sessionmaker[AsyncSession]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    event.listen(
        engine.sync_engine,
        "connect",
        lambda connection, _record: connection.execute("PRAGMA foreign_keys=ON"),
    )
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    return async_sessionmaker(engine, expire_on_commit=False)


def _credential(
    credential_id: str,
    *,
    created_by: str,
    organization_id: str | None = None,
    owner_user_id: str | None = None,
) -> OrganizationCredential:
    return OrganizationCredential(
        id=credential_id,
        organization_id=organization_id,
        owner_user_id=owner_user_id,
        scope="user" if owner_user_id else "organization",
        name=credential_id.upper(),
        label="szymon@example.test",
        safe_metadata={"account_email": "szymon@example.test"},
        ciphertext="secret-ciphertext",
        kms_key_name="test-key",
        value_fingerprint="fingerprint",
        created_by_user_id=created_by,
        updated_by_user_id=created_by,
        created_at=NOW,
        updated_at=NOW,
    )


def _api_key(
    key_id: str,
    *,
    organization_id: str,
    created_by: str,
    created_for: str | None,
    device_name: str | None = None,
) -> OrganizationApiKey:
    return OrganizationApiKey(
        id=key_id,
        organization_id=organization_id,
        label=key_id,
        device_name=device_name,
        key_prefix=key_id,
        key_hash=key_id,
        key_kind=OrganizationApiKeyKind.MANUAL,
        key_type="routing",
        created_by_user_id=created_by,
        created_for_user_id=created_for,
        created_at=NOW,
    )


def _routing_request(request_id: str, *, organization_id: str) -> RoutingRequest:
    return RoutingRequest(
        id=request_id,
        organization_id=organization_id,
        request_id=request_id,
        stream=False,
        status="completed",
        message_count=1,
        has_tools=False,
        blob_bucket=BUCKET,
        request_blob_key=f"routing/{organization_id}/{request_id}/request.json",
        response_blob_key=f"routing/{organization_id}/{request_id}/response.json",
        received_at=NOW,
        created_at=NOW,
    )


async def _seed(session: AsyncSession, store: InMemoryObjectStore) -> None:
    """Szymon has a personal org and is a member of a team owned by Ben."""
    session.add_all(
        [
            User(
                id="usr_szymon",
                supabase_user_id="sup_szymon",
                email="szymon@example.test",
                display_name="Szymon",
            ),
            User(
                id="usr_ben",
                supabase_user_id="sup_ben",
                email="ben@example.test",
            ),
        ]
    )
    await session.flush()
    session.add_all(
        [
            Organization(
                id="org_personal",
                name="Szymon's Org",
                slug="szymon",
                created_by_user_id="usr_szymon",
                personal_owner_user_id="usr_szymon",
            ),
            Organization(
                id="org_team",
                name="Team",
                slug="team",
                created_by_user_id="usr_ben",
            ),
        ]
    )
    await session.flush()
    session.add_all(
        [
            OrganizationMembership(
                organization_id="org_personal",
                user_id="usr_szymon",
                role=OrganizationRole.OWNER,
            ),
            OrganizationMembership(
                organization_id="org_team",
                user_id="usr_ben",
                role=OrganizationRole.OWNER,
            ),
            OrganizationMembership(
                organization_id="org_team",
                user_id="usr_szymon",
                role=OrganizationRole.OWNER,
            ),
            ModelRouter(
                id="rtr_personal",
                organization_id="org_personal",
                name="personal",
                provider_names=["openai"],
                created_by_user_id="usr_szymon",
                created_at=NOW,
                updated_at=NOW,
            ),
            _credential(
                "cred_codex", created_by="usr_szymon", owner_user_id="usr_szymon"
            ),
            _credential(
                "cred_personal_org",
                created_by="usr_szymon",
                organization_id="org_personal",
            ),
            _credential(
                "cred_team", created_by="usr_szymon", organization_id="org_team"
            ),
            _api_key(
                "key_personal",
                organization_id="org_personal",
                created_by="usr_szymon",
                created_for=None,
            ),
            _api_key(
                "key_team_device",
                organization_id="org_team",
                created_by="usr_szymon",
                created_for="usr_szymon",
                device_name="szymon-macbook",
            ),
            _api_key(
                "key_team_shared",
                organization_id="org_team",
                created_by="usr_szymon",
                created_for=None,
            ),
            OrganizationInvitation(
                id="oinv_szymon",
                organization_id="org_team",
                email="Szymon@example.test",
                role=OrganizationRole.MEMBER,
                invited_by_user_id="usr_ben",
            ),
            OrganizationInvitation(
                id="oinv_personal_friend",
                organization_id="org_personal",
                email="friend@example.test",
                role=OrganizationRole.MEMBER,
                invited_by_user_id="usr_szymon",
            ),
            _routing_request("rr_personal", organization_id="org_personal"),
            _routing_request("rr_team", organization_id="org_team"),
        ]
    )
    await session.commit()
    for request in await session.scalars(select(RoutingRequest)):
        for key in (request.request_blob_key, request.response_blob_key):
            await store.write_object(
                bucket=BUCKET,
                object_key=key,
                content_type="application/json",
                payload=b"{}",
            )


@pytest.mark.asyncio
async def test_erase_user_removes_personal_data_and_keeps_shared_team_data() -> None:
    session_factory = await _session_factory()
    store = InMemoryObjectStore()
    async with session_factory() as session:
        await _seed(session, store)
        result = await UserErasureService(object_store=store).erase_user(
            session, user_id="usr_szymon", confirm_email=" SZYMON@example.test "
        )

    assert result.erased_organization_ids == ["org_personal"]
    assert result.left_organization_ids == ["org_team"]
    assert result.credentials_wiped == 2
    assert result.api_keys_revoked == 2
    assert result.routing_requests_deleted == 1
    assert result.blobs_deleted == 2

    async with session_factory() as session:
        user = await session.get(User, "usr_szymon")
        assert user is not None
        assert user.email == "usr_szymon@erased.invalid"
        assert user.display_name is None
        assert user.supabase_user_id == "erased:usr_szymon"

        personal = await session.get(Organization, "org_personal")
        assert personal is not None
        assert personal.deleted_at is not None
        assert personal.name == "Erased Organization"
        team = await session.get(Organization, "org_team")
        assert team is not None and team.deleted_at is None

        credentials = {
            c.id: c for c in await session.scalars(select(OrganizationCredential))
        }
        for credential_id in ("cred_codex", "cred_personal_org"):
            wiped = credentials[credential_id]
            assert wiped.ciphertext == ""
            assert wiped.safe_metadata == {}
            assert wiped.label is None
            assert wiped.deleted_at is not None
        assert credentials["cred_team"].ciphertext == "secret-ciphertext"

        keys = {k.id: k for k in await session.scalars(select(OrganizationApiKey))}
        assert keys["key_personal"].revoked_at is not None
        assert keys["key_team_device"].revoked_at is not None
        assert keys["key_team_device"].label == "Erased Key"
        assert keys["key_team_device"].device_name is None
        assert keys["key_team_shared"].revoked_at is None
        assert keys["key_team_shared"].label == "key_team_shared"

        # Pending invite to an erased org goes even though its recipient differs.
        assert list(await session.scalars(select(OrganizationInvitation))) == []
        memberships = list(
            await session.scalars(
                select(OrganizationMembership.organization_id).where(
                    OrganizationMembership.user_id == "usr_szymon"
                )
            )
        )
        assert memberships == ["org_personal"]
        remaining = list(await session.scalars(select(RoutingRequest.id)))
        assert remaining == ["rr_team"]

    assert (
        await store.get_object_metadata(
            bucket=BUCKET, object_key="routing/org_personal/rr_personal/request.json"
        )
        is None
    )
    assert (
        await store.get_object_metadata(
            bucket=BUCKET, object_key="routing/org_team/rr_team/request.json"
        )
        is not None
    )


@pytest.mark.asyncio
async def test_erase_user_clears_api_key_attribution_in_shared_org() -> None:
    session_factory = await _session_factory()
    store = InMemoryObjectStore()
    async with session_factory() as session:
        await _seed(session, store)
        shared_key = await session.get(OrganizationApiKey, "key_team_shared")
        assert shared_key is not None
        shared_key.attributed_to_user_id = "usr_szymon"
        await session.commit()

        result = await UserErasureService(object_store=store).erase_user(
            session, user_id="usr_szymon", confirm_email="szymon@example.test"
        )

    assert result.left_organization_ids == ["org_team"]
    async with session_factory() as session:
        shared_key = await session.get(OrganizationApiKey, "key_team_shared")
        assert shared_key is not None
        assert shared_key.attributed_to_user_id is None
        assert shared_key.revoked_at is None


@pytest.mark.asyncio
async def test_erase_user_requires_matching_email() -> None:
    session_factory = await _session_factory()
    store = InMemoryObjectStore()
    async with session_factory() as session:
        await _seed(session, store)
        with pytest.raises(ValueError, match="does not match"):
            await UserErasureService(object_store=store).erase_user(
                session, user_id="usr_szymon", confirm_email="ben@example.test"
            )
        with pytest.raises(LookupError):
            await UserErasureService(object_store=store).erase_user(
                session, user_id="usr_missing", confirm_email="x@example.test"
            )

    async with session_factory() as session:
        user = await session.get(User, "usr_szymon")
        assert user is not None and user.email == "szymon@example.test"


@pytest.mark.asyncio
async def test_erase_user_refuses_sole_owner_of_shared_org() -> None:
    session_factory = await _session_factory()
    store = InMemoryObjectStore()
    async with session_factory() as session:
        await _seed(session, store)
        ben = await session.get(
            OrganizationMembership,
            {"organization_id": "org_team", "user_id": "usr_ben"},
        )
        assert ben is not None
        ben.role = OrganizationRole.MEMBER
        await session.commit()

        with pytest.raises(ValueError, match="only owner"):
            await UserErasureService(object_store=store).erase_user(
                session, user_id="usr_szymon", confirm_email="szymon@example.test"
            )

    assert (
        await store.get_object_metadata(
            bucket=BUCKET, object_key="routing/org_personal/rr_personal/request.json"
        )
        is not None
    )
