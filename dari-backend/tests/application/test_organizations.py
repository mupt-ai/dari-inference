from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
import hashlib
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
    OrganizationAccessError,
    OrganizationApiKeyNotFoundError,
    OrganizationInvitationEmail,
    OrganizationInvitationEmailError,
    OrganizationInvitationError,
    OrganizationMembershipLimitExceededError,
    OrganizationMemberNotFoundError,
    OrganizationMemberRoleConflictError,
    OrganizationMemberService,
    OrganizationNotFoundError,
    OrganizationPermissionError,
    OrganizationService,
)
from agent_host.application import organizations as organization_module
from agent_host.contracts import (
    BootstrapUserRequest,
    CreateOrganizationApiKeyRequest,
    CreateOrganizationRequest,
    EnsureManagedCliApiKeyRequest,
    InviteOrganizationMemberRequest,
    SetOrganizationApiKeyAttributionRequest,
    UpdateOrganizationMemberRoleRequest,
)
from agent_host.db import (
    Agent,
    Organization,
    OrganizationApiKey,
    OrganizationCreditGrant,
    OrganizationInvitation,
    OrganizationMembership,
    User,
    metadata,
)
from agent_host.domain import OrganizationApiKeyKind, OrganizationRole


class _UnexpectedInvitationEmailSender:
    async def send_organization_invitation(
        self,
        invitation: OrganizationInvitationEmail,
    ) -> None:
        raise AssertionError("this test should not send invitation emails")


def _organization_service() -> OrganizationService:
    return OrganizationService(
        invitation_email_sender=_UnexpectedInvitationEmailSender(),
    )


def test_api_key_builder_rejects_overlapping_user_identities() -> None:
    service = _organization_service()

    with pytest.raises(ValueError, match="cannot be both created for a user"):
        service._build_api_key_record(
            organization_id="org_test",
            label="Invalid",
            key_kind=OrganizationApiKeyKind.MANUAL,
            created_by_user_id="usr_creator",
            created_for_user_id="usr_created_for",
            attributed_to_user_id="usr_attributed",
            device_name=None,
            expires_at=None,
            key_type="management",
        )


class _CapturingInvitationEmailSender:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.sent: list[OrganizationInvitationEmail] = []

    async def send_organization_invitation(
        self,
        invitation: OrganizationInvitationEmail,
    ) -> None:
        self.sent.append(invitation)
        if self.fail:
            raise OrganizationInvitationEmailError("email down")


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


async def test_personal_organization_gets_initial_trial_credit_grant() -> None:
    engine, session_factory = await build_sqlite_engine_and_factory()
    service = _organization_service()
    try:
        async with session_factory() as session:
            response = await service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_personal_credit",
                    email="personal-credit@gmail.com",
                    display_name="Personal Credit",
                    email_verified=True,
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


async def _bootstrap_and_count_personal_grants(
    service: OrganizationService,
    session: AsyncSession,
    request: BootstrapUserRequest,
) -> int:
    response = await service.bootstrap_user(session, request)
    return len(
        (
            await session.execute(
                select(OrganizationCreditGrant).where(
                    OrganizationCreditGrant.organization_id
                    == response.organizations[0].id
                )
            )
        )
        .scalars()
        .all()
    )


@pytest.mark.asyncio
async def test_trial_credit_requires_verified_allowlisted_email_domain() -> None:
    engine, session_factory = await build_sqlite_engine_and_factory()
    service = _organization_service()
    try:
        async with session_factory() as session:
            unverified_gmail_grants = await _bootstrap_and_count_personal_grants(
                service,
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_unverified_gmail",
                    email="unverified@gmail.com",
                    email_verified=False,
                ),
            )
            verified_other_domain_grants = await _bootstrap_and_count_personal_grants(
                service,
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_verified_other",
                    email="verified@disposable.example",
                    email_verified=True,
                ),
            )
    finally:
        await engine.dispose()

    assert unverified_gmail_grants == 0
    assert verified_other_domain_grants == 0


@pytest.mark.asyncio
async def test_trial_credit_granted_once_after_user_becomes_verified() -> None:
    engine, session_factory = await build_sqlite_engine_and_factory()
    service = _organization_service()
    unverified = BootstrapUserRequest(
        supabase_user_id="sup_becomes_verified",
        email="late-verify@gmail.com",
        email_verified=False,
    )
    verified = BootstrapUserRequest(
        supabase_user_id="sup_becomes_verified",
        email="late-verify@gmail.com",
        email_verified=True,
    )
    try:
        async with session_factory() as session:
            first_login_grants = await _bootstrap_and_count_personal_grants(
                service, session, unverified
            )
        async with session_factory() as session:
            verified_login_grants = await _bootstrap_and_count_personal_grants(
                service, session, verified
            )
        async with session_factory() as session:
            repeat_login_grants = await _bootstrap_and_count_personal_grants(
                service, session, verified
            )
    finally:
        await engine.dispose()

    assert first_login_grants == 0
    assert verified_login_grants == 1
    assert repeat_login_grants == 1


@pytest.mark.asyncio
async def test_trial_credit_deduped_across_gmail_alias_accounts() -> None:
    engine, session_factory = await build_sqlite_engine_and_factory()
    service = _organization_service()
    try:
        async with session_factory() as session:
            original_grants = await _bootstrap_and_count_personal_grants(
                service,
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_alias_original",
                    email="farm.er+one@gmail.com",
                    email_verified=True,
                ),
            )
            dot_alias_grants = await _bootstrap_and_count_personal_grants(
                service,
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_alias_dots",
                    email="farmer@gmail.com",
                    email_verified=True,
                ),
            )
            googlemail_alias_grants = await _bootstrap_and_count_personal_grants(
                service,
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_alias_googlemail",
                    email="f.armer+two@googlemail.com",
                    email_verified=True,
                ),
            )
            distinct_inbox_grants = await _bootstrap_and_count_personal_grants(
                service,
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_alias_distinct",
                    email="someone-else@googlemail.com",
                    email_verified=True,
                ),
            )
    finally:
        await engine.dispose()

    assert original_grants == 1
    assert dot_alias_grants == 0
    assert googlemail_alias_grants == 0
    assert distinct_inbox_grants == 1


@pytest.mark.asyncio
async def test_email_change_does_not_unburn_trial_inbox() -> None:
    engine, session_factory = await build_sqlite_engine_and_factory()
    service = _organization_service()
    try:
        async with session_factory() as session:
            granted = await _bootstrap_and_count_personal_grants(
                service,
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_email_changer",
                    email="burner@gmail.com",
                    email_verified=True,
                ),
            )
        async with session_factory() as session:
            # Same account switches its Supabase email to a different inbox,
            # freeing burner@gmail.com from any live user row.
            await service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_email_changer",
                    email="new-identity@gmail.com",
                    email_verified=True,
                ),
            )
        async with session_factory() as session:
            alias_grants = await _bootstrap_and_count_personal_grants(
                service,
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_email_changer_alias",
                    email="bur.ner+again@gmail.com",
                    email_verified=True,
                ),
            )
    finally:
        await engine.dispose()

    assert granted == 1
    assert alias_grants == 0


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
async def test_organization_error_helpers_and_slug_allocation() -> None:
    engine, session_factory = await build_sqlite_engine_and_factory()
    service = _organization_service()
    try:
        async with session_factory() as session:
            user = User(
                id="usr_slug",
                supabase_user_id="sup_slug",
                email="slug@example.test",
                display_name="Slug User",
            )
            organization = Organization(
                id="org_slug",
                name="Dupe",
                slug="dupe",
                created_by_user_id=user.id,
            )
            session.add_all([user, organization])
            await session.commit()

            with pytest.raises(OrganizationAccessError):
                await service.require_user_id(
                    session,
                    supabase_user_id="sup_missing",
                )
            with pytest.raises(OrganizationAccessError):
                await service._require_user(session, "usr_missing")
            with pytest.raises(OrganizationNotFoundError):
                await organization_module._require_admin_membership(
                    session,
                    organization_id="org_missing",
                    user_id=user.id,
                )

            assert await service._allocate_unique_slug(session, "Dupe") == "dupe-2"
    finally:
        await engine.dispose()

    with pytest.raises(ValueError, match="Email must be non-empty"):
        organization_module._normalize_email(" ")
    assert organization_module._optional_string(None) is None
    assert organization_module._optional_string("  ") is None
    assert organization_module._email_domain("no-at-symbol") is None


@pytest.mark.asyncio
async def test_invitation_existing_member_and_acceptance_edges() -> None:
    engine, session_factory = await build_sqlite_engine_and_factory()
    service = _organization_service()
    try:
        async with session_factory() as session:
            owner_response = await service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_owner",
                    email="owner@example.test",
                    display_name="Owner",
                ),
            )
            organization_id = owner_response.organizations[0].id
            member = User(
                id="usr_member",
                supabase_user_id="sup_member",
                email="member@example.test",
                display_name="Member",
            )
            other = User(
                id="usr_other",
                supabase_user_id="sup_other",
                email="other@example.test",
                display_name="Other",
            )
            session.add_all([member, other])
            session.add(
                OrganizationMembership(
                    organization_id=organization_id,
                    user_id=member.id,
                    role=OrganizationRole.MEMBER,
                )
            )
            mismatch_invitation = OrganizationInvitation(
                id="oinv_mismatch",
                organization_id=organization_id,
                email="member@example.test",
                role=OrganizationRole.ADMIN,
                invited_by_user_id=owner_response.user_id,
            )
            session.add(mismatch_invitation)
            await session.commit()

            with pytest.raises(OrganizationInvitationError, match="already a member"):
                await service.invite_member(
                    session,
                    organization_id,
                    InviteOrganizationMemberRequest(
                        email="member@example.test",
                        role=OrganizationRole.ADMIN,
                    ),
                    user_id=owner_response.user_id,
                )
            with pytest.raises(OrganizationInvitationError, match="no longer"):
                await service.accept_invitation(
                    session,
                    "oinv_missing",
                    user_id=member.id,
                )
            with pytest.raises(OrganizationInvitationError, match="does not match"):
                await service.accept_invitation(
                    session,
                    mismatch_invitation.id,
                    user_id=other.id,
                )

            summary = await service.accept_invitation(
                session,
                mismatch_invitation.id,
                user_id=member.id,
            )

            assert summary.id == organization_id
            assert summary.role is OrganizationRole.MEMBER
            assert mismatch_invitation.accepted_at is not None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_api_key_revoke_and_authentication_edges() -> None:
    engine, session_factory = await build_sqlite_engine_and_factory()
    service = _organization_service()
    try:
        async with session_factory() as session:
            response = await service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_keys",
                    email="keys@example.test",
                    display_name="Keys",
                ),
            )
            organization_id = response.organizations[0].id

            with pytest.raises(OrganizationApiKeyNotFoundError):
                await service.revoke_api_key(
                    session,
                    organization_id,
                    "oak_missing",
                    user_id=response.user_id,
                )

            expired = await service.create_api_key(
                session,
                organization_id,
                CreateOrganizationApiKeyRequest(
                    label="Expired",
                    expires_at=datetime.now(tz=UTC) - timedelta(seconds=1),
                ),
                user_id=response.user_id,
            )
            assert (
                await service.authenticate_api_key(
                    session,
                    plaintext_key=expired.api_key,
                )
                is None
            )

            active = await service.create_api_key(
                session,
                organization_id,
                CreateOrganizationApiKeyRequest(label="Active"),
                user_id=response.user_id,
            )
            active_hash = hashlib.sha256(active.api_key.encode("utf-8")).hexdigest()
            record = (
                await session.execute(
                    select(OrganizationApiKey).where(
                        OrganizationApiKey.key_hash == active_hash
                    )
                )
            ).scalar_one()
            record.organization_id = "org_deleted"
            session.add(
                Organization(
                    id="org_deleted",
                    name="Deleted",
                    slug="deleted",
                    created_by_user_id=response.user_id,
                    deleted_at=datetime.now(tz=UTC),
                )
            )
            await session.commit()

            assert (
                await service.authenticate_api_key(
                    session,
                    plaintext_key=active.api_key,
                )
                is None
            )

            manual = service._build_api_key_record(
                organization_id=organization_id,
                label="Manual",
                key_kind=OrganizationApiKeyKind.MANUAL,
                created_by_user_id=response.user_id,
                created_for_user_id=None,
                attributed_to_user_id=response.user_id,
                device_name=None,
                expires_at=None,
                key_type="management",
            )
            manual.record.revoked_at = datetime.now(tz=UTC)
            session.add(manual.record)
            await session.commit()
            assert (
                await service.authenticate_api_key(
                    session,
                    plaintext_key=manual.plaintext_key,
                )
                is None
            )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_api_key_last_used_touch_is_throttled() -> None:
    engine, session_factory = await build_sqlite_engine_and_factory()
    service = _organization_service()
    try:
        async with session_factory() as session:
            response = await service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_deferred_key_touch",
                    email="deferred-key-touch@example.test",
                    display_name="Deferred Key Touch",
                ),
            )
            organization_id = response.organizations[0].id
            issued = await service.create_api_key(
                session,
                organization_id,
                CreateOrganizationApiKeyRequest(label="Deferred Touch"),
                user_id=response.user_id,
            )
            record = await session.get(OrganizationApiKey, issued.metadata.id)
            assert record is not None
            assert record.last_used_at is None

            authenticated = await service.authenticate_api_key(
                session,
                plaintext_key=issued.api_key,
                touch_last_used=False,
            )
            await session.refresh(record)
            assert authenticated is not None
            assert record.last_used_at is None

            authenticated = await service.authenticate_api_key(
                session,
                plaintext_key=issued.api_key,
            )
            await session.refresh(record)
            assert authenticated is not None
            assert record.last_used_at is not None
            first_touch = record.last_used_at

            await service.authenticate_api_key(
                session,
                plaintext_key=issued.api_key,
            )
            await session.refresh(record)
            assert record.last_used_at == first_touch

            stale_touch = datetime.now(tz=UTC) - timedelta(minutes=2)
            record.last_used_at = stale_touch
            await session.commit()
            await service.authenticate_api_key(
                session,
                plaintext_key=issued.api_key,
            )
            await session.refresh(record)
            assert record.last_used_at is not None
            assert record.last_used_at.replace(tzinfo=UTC) > stale_touch
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_api_key_attribution_is_administrative_and_clearable() -> None:
    engine, session_factory = await build_sqlite_engine_and_factory()
    service = _organization_service()
    try:
        async with session_factory() as session:
            owner = await service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_attribution_owner",
                    email="attribution-owner@example.test",
                    display_name="Attribution Owner",
                ),
            )
            organization_id = owner.organizations[0].id
            member = User(
                id="usr_attributed_member",
                supabase_user_id="sup_attributed_member",
                email="attributed@example.test",
                display_name="Attributed Member",
            )
            outsider = User(
                id="usr_attribution_outsider",
                supabase_user_id="sup_attribution_outsider",
                email="outsider@example.test",
                display_name="Outsider",
            )
            session.add_all([member, outsider])
            session.add(
                OrganizationMembership(
                    organization_id=organization_id,
                    user_id=member.id,
                    role=OrganizationRole.MEMBER,
                )
            )
            await session.commit()

            issued = await service.create_api_key(
                session,
                organization_id,
                CreateOrganizationApiKeyRequest(label="Attributed Key"),
                user_id=owner.user_id,
            )
            assert issued.metadata.attributed_to_user_id == owner.user_id

            creator_auth = await service.authenticate_api_key(
                session,
                plaintext_key=issued.api_key,
            )
            assert creator_auth is not None
            assert creator_auth.effective_user_id == owner.user_id
            assert creator_auth.credential_user_id == owner.user_id

            attributed = await service.set_api_key_attribution(
                session,
                organization_id,
                issued.metadata.id,
                SetOrganizationApiKeyAttributionRequest(user_id=member.id),
                user_id=owner.user_id,
            )

            assert attributed.attributed_to_user_id == member.id

            authenticated = await service.authenticate_api_key(
                session,
                plaintext_key=issued.api_key,
            )
            assert authenticated is not None
            assert authenticated.effective_user_id == owner.user_id
            assert authenticated.credential_user_id == member.id

            with pytest.raises(OrganizationPermissionError):
                await service.set_api_key_attribution(
                    session,
                    organization_id,
                    issued.metadata.id,
                    SetOrganizationApiKeyAttributionRequest(user_id=member.id),
                    user_id=member.id,
                )

            listed = await service.list_api_keys(
                session,
                organization_id,
                user_id=owner.user_id,
            )
            listed_key = next(item for item in listed if item.id == issued.metadata.id)
            assert listed_key.attributed_to_user_id == member.id

            with pytest.raises(ValueError, match="current organization member"):
                await service.set_api_key_attribution(
                    session,
                    organization_id,
                    issued.metadata.id,
                    SetOrganizationApiKeyAttributionRequest(user_id=outsider.id),
                    user_id=owner.user_id,
                )

            created_for = service._build_api_key_record(
                organization_id=organization_id,
                label="Created For User",
                key_kind=OrganizationApiKeyKind.MANUAL,
                created_by_user_id=owner.user_id,
                created_for_user_id=owner.user_id,
                attributed_to_user_id=None,
                device_name=None,
                expires_at=None,
                key_type="management",
            )
            session.add(created_for.record)
            await session.commit()
            with pytest.raises(ValueError, match="cannot also be attributed"):
                await service.set_api_key_attribution(
                    session,
                    organization_id,
                    created_for.record.id,
                    SetOrganizationApiKeyAttributionRequest(user_id=member.id),
                    user_id=owner.user_id,
                )

            cleared = await service.set_api_key_attribution(
                session,
                organization_id,
                issued.metadata.id,
                SetOrganizationApiKeyAttributionRequest(user_id=None),
                user_id=owner.user_id,
            )
            assert cleared.attributed_to_user_id is None

            cleared_auth = await service.authenticate_api_key(
                session,
                plaintext_key=issued.api_key,
            )
            assert cleared_auth is not None
            assert cleared_auth.credential_user_id is None

            await service.revoke_api_key(
                session,
                organization_id,
                issued.metadata.id,
                user_id=owner.user_id,
            )
            for attributed_user_id in (member.id, None):
                with pytest.raises(ValueError, match="Revoked API keys"):
                    await service.set_api_key_attribution(
                        session,
                        organization_id,
                        issued.metadata.id,
                        SetOrganizationApiKeyAttributionRequest(
                            user_id=attributed_user_id
                        ),
                        user_id=owner.user_id,
                    )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_organization_service_invitation_member_and_identity_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, session_factory = await build_sqlite_engine_and_factory()
    sender = _CapturingInvitationEmailSender()
    service = OrganizationService(
        invitation_email_sender=sender,
    )
    identify_calls: list[tuple[str, dict[str, object]]] = []

    async def capture_identify_user(**kwargs: object) -> None:
        identify_calls.append(("user", dict(kwargs)))

    async def capture_group_identify(**kwargs: object) -> None:
        identify_calls.append(("group", dict(kwargs)))

    monkeypatch.setattr(organization_module, "identify_user", capture_identify_user)
    monkeypatch.setattr(organization_module, "group_identify", capture_group_identify)
    try:
        async with session_factory() as session:
            owner = await service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_invite_owner",
                    email="owner-invite@example.test",
                    display_name="Owner Invite",
                ),
            )
            member = User(
                id="usr_invited",
                supabase_user_id="sup_invited",
                email="invited@example.test",
                display_name="Invited",
            )
            admin = User(
                id="usr_platform_admin",
                supabase_user_id="sup_platform_admin",
                email="avyay@mupt.ai",
                display_name="Platform Admin",
            )
            session.add_all([member, admin])
            await session.commit()
            organization_id = owner.organizations[0].id

            invited = await service.invite_member(
                session,
                organization_id,
                InviteOrganizationMemberRequest(
                    email="INVITED@example.test",
                    role=OrganizationRole.ADMIN,
                ),
                user_id=owner.user_id,
            )
            members_before = await OrganizationMemberService(service).list_members(
                session,
                organization_id,
                user_id=owner.user_id,
            )
            accepted = await service.accept_invitation(
                session,
                invited.id,
                user_id=member.id,
            )
            fetched = await service.get_organization(
                session,
                organization_id,
                user_id=member.id,
            )
            platform_membership = await service.require_membership(
                session,
                organization_id=organization_id,
                user_id=admin.id,
            )
            await service.sync_posthog_identity(
                session,
                user_id=member.id,
                organization_id=organization_id,
            )
            await service.sync_posthog_identity(
                session,
                user_id=None,
                organization_id=None,
            )

        assert invited.email == "invited@example.test"
        assert sender.sent[0].organization_id == organization_id
        assert [member.email for member in members_before] == [
            "owner-invite@example.test"
        ]
        assert accepted.role is OrganizationRole.ADMIN
        assert fetched.role is OrganizationRole.ADMIN
        assert platform_membership.role is OrganizationRole.ADMIN
        assert [kind for kind, _ in identify_calls][-2:] == ["user", "group"]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_organization_member_service_role_update_paths() -> None:
    engine, session_factory = await build_sqlite_engine_and_factory()
    organization_service = _organization_service()
    member_service = OrganizationMemberService(organization_service)
    try:
        async with session_factory() as session:
            owner = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_role_path_owner",
                    email="role-path-owner@example.test",
                    display_name="Role Path Owner",
                ),
            )
            member = User(
                id="usr_role_path_member",
                supabase_user_id="sup_role_path_member",
                email="role-path-member@example.test",
                display_name="Role Path Member",
            )
            session.add(member)
            session.add(
                OrganizationMembership(
                    organization_id=owner.organizations[0].id,
                    user_id=member.id,
                    role=OrganizationRole.ADMIN,
                )
            )
            await session.commit()

            unchanged = await member_service.update_role(
                session,
                owner.organizations[0].id,
                member.id,
                UpdateOrganizationMemberRoleRequest(
                    role=OrganizationRole.ADMIN,
                    expected_role=OrganizationRole.ADMIN,
                ),
                user_id=member.id,
            )
            demoted = await member_service.update_role(
                session,
                owner.organizations[0].id,
                member.id,
                UpdateOrganizationMemberRoleRequest(
                    role=OrganizationRole.MEMBER,
                    expected_role=OrganizationRole.ADMIN,
                ),
                user_id=owner.user_id,
            )
            with pytest.raises(OrganizationMemberRoleConflictError, match="changed"):
                await member_service.update_role(
                    session,
                    owner.organizations[0].id,
                    member.id,
                    UpdateOrganizationMemberRoleRequest(
                        role=OrganizationRole.ADMIN,
                        expected_role=OrganizationRole.ADMIN,
                    ),
                    user_id=owner.user_id,
                )
            with pytest.raises(OrganizationMemberNotFoundError, match="usr_missing"):
                await member_service.update_role(
                    session,
                    owner.organizations[0].id,
                    "usr_missing",
                    UpdateOrganizationMemberRoleRequest(
                        role=OrganizationRole.MEMBER,
                        expected_role=OrganizationRole.ADMIN,
                    ),
                    user_id=owner.user_id,
                )
            with pytest.raises(
                OrganizationMemberRoleConflictError,
                match="personal organization owner",
            ):
                await member_service.update_role(
                    session,
                    owner.organizations[0].id,
                    owner.user_id,
                    UpdateOrganizationMemberRoleRequest(
                        role=OrganizationRole.ADMIN,
                        expected_role=OrganizationRole.OWNER,
                    ),
                    user_id=owner.user_id,
                )

        assert unchanged.role is OrganizationRole.ADMIN
        assert demoted.role is OrganizationRole.MEMBER
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_admin_cannot_rewrite_pending_owner_invitation() -> None:
    engine, session_factory = await build_sqlite_engine_and_factory()
    sender = _CapturingInvitationEmailSender()
    service = OrganizationService(invitation_email_sender=sender)
    try:
        async with session_factory() as session:
            owner = await service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_pending_owner_inviter",
                    email="pending-owner-inviter@example.test",
                    display_name="Pending Owner Inviter",
                ),
            )
            admin = User(
                id="usr_pending_owner_admin",
                supabase_user_id="sup_pending_owner_admin",
                email="pending-owner-admin@example.test",
                display_name="Pending Owner Admin",
            )
            invitee = User(
                id="usr_pending_owner_invitee",
                supabase_user_id="sup_pending_owner_invitee",
                email="pending-owner@example.test",
                display_name="Pending Owner Invitee",
            )
            session.add_all([admin, invitee])
            session.add(
                OrganizationMembership(
                    organization_id=owner.organizations[0].id,
                    user_id=admin.id,
                    role=OrganizationRole.ADMIN,
                )
            )
            await session.commit()

            invitation = await service.invite_member(
                session,
                owner.organizations[0].id,
                InviteOrganizationMemberRequest(
                    email="pending-owner@example.test",
                    role=OrganizationRole.OWNER,
                ),
                user_id=owner.user_id,
            )
            with pytest.raises(OrganizationPermissionError):
                await service.invite_member(
                    session,
                    owner.organizations[0].id,
                    InviteOrganizationMemberRequest(
                        email="pending-owner@example.test",
                        role=OrganizationRole.MEMBER,
                    ),
                    user_id=admin.id,
                )
            persisted = await session.get(OrganizationInvitation, invitation.id)

        assert persisted is not None
        assert persisted.role is OrganizationRole.OWNER
        assert len(sender.sent) == 1
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_organization_service_delete_managed_key_and_email_failure_paths() -> (
    None
):
    engine, session_factory = await build_sqlite_engine_and_factory()
    service = _organization_service()
    try:
        async with session_factory() as session:
            owner = await service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_owner_delete",
                    email="owner-delete@example.test",
                    display_name="Owner Delete",
                ),
            )
            team = await service.create_organization(
                session,
                CreateOrganizationRequest(name="Delete Me"),
                user_id=owner.user_id,
            )
            admin_user = User(
                id="usr_delete_admin",
                supabase_user_id="sup_delete_admin",
                email="delete-admin@example.test",
                display_name="Delete Admin",
            )
            session.add(admin_user)
            session.add(
                OrganizationMembership(
                    organization_id=team.id,
                    user_id=admin_user.id,
                    role=OrganizationRole.ADMIN,
                )
            )
            session.add(
                Agent(
                    id="agt_delete",
                    name="delete-agent",
                    organization_id=team.id,
                    active_version_id=None,
                    created_at=datetime.now(tz=UTC),
                )
            )
            await session.commit()

            with pytest.raises(OrganizationPermissionError):
                await service.delete_organization(
                    session,
                    team.id,
                    user_id=admin_user.id,
                )
            with pytest.raises(OrganizationPermissionError, match="Personal"):
                await service.delete_organization(
                    session,
                    owner.organizations[0].id,
                    user_id=owner.user_id,
                )
            deleted = await service.delete_organization(
                session,
                team.id,
                user_id=owner.user_id,
            )
            deleted_record = await session.get(Organization, team.id)
            agent = await session.get(Agent, "agt_delete")
            first_key = await service.ensure_managed_cli_api_key(
                session,
                owner.organizations[0].id,
                EnsureManagedCliApiKeyRequest(device_name="laptop"),
                user_id=owner.user_id,
            )
            second_key = await service.ensure_managed_cli_api_key(
                session,
                owner.organizations[0].id,
                EnsureManagedCliApiKeyRequest(device_name=None),
                user_id=owner.user_id,
            )
            revoked = await service.revoke_api_key(
                session,
                owner.organizations[0].id,
                second_key.metadata.id,
                user_id=owner.user_id,
            )

        assert deleted.id == team.id
        assert deleted_record is not None
        assert deleted_record.deleted_at is not None
        assert agent is not None
        assert agent.deleted_at is not None
        assert first_key.metadata.device_name == "laptop"
        assert second_key.metadata.label == "Managed CLI"
        assert second_key.metadata.created_for_user_id == owner.user_id
        assert second_key.metadata.attributed_to_user_id is None
        assert revoked.revoked_at is not None
    finally:
        await engine.dispose()

    failing_sender = _CapturingInvitationEmailSender(fail=True)
    failing_service = OrganizationService(
        invitation_email_sender=failing_sender,
    )
    engine, session_factory = await build_sqlite_engine_and_factory()
    try:
        async with session_factory() as session:
            owner = await failing_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_email_failure_owner",
                    email="email-failure-owner@example.test",
                    display_name="Email Failure Owner",
                ),
            )
            with pytest.raises(OrganizationInvitationEmailError):
                await failing_service.invite_member(
                    session,
                    owner.organizations[0].id,
                    InviteOrganizationMemberRequest(
                        email="new-member@example.test",
                        role=OrganizationRole.MEMBER,
                    ),
                    user_id=owner.user_id,
                )
            invitations = (
                (await session.execute(select(OrganizationInvitation))).scalars().all()
            )

        assert invitations == []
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


@pytest.mark.asyncio
async def test_ensure_test_api_key_never_adopts_existing_real_keys() -> None:
    engine, session_factory = await build_sqlite_engine_and_factory()
    service = _organization_service()
    try:
        async with session_factory() as session:
            response = await service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_shim_guard",
                    email="shim-guard@example.test",
                    display_name="Shim Guard",
                ),
            )
            organization_id = response.organizations[0].id
            routing = await service.create_api_key(
                session,
                organization_id,
                CreateOrganizationApiKeyRequest(label="Routing", key_type="routing"),
                user_id=response.user_id,
            )

            assert (
                await service.ensure_test_api_key(
                    session,
                    plaintext_key=routing.api_key,
                )
                is None
            )

            stored = (
                await session.execute(
                    select(OrganizationApiKey).where(
                        OrganizationApiKey.id == routing.metadata.id
                    )
                )
            ).scalar_one()
            assert stored.key_type == "routing"
            assert stored.organization_id == organization_id
            suffix = hashlib.sha256(routing.api_key.encode("utf-8")).hexdigest()[:12]
            assert await session.get(Organization, f"org_test_{suffix}") is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_ensure_test_api_key_survives_prefix_collisions_and_revives_own_keys() -> (
    None
):
    engine, session_factory = await build_sqlite_engine_and_factory()
    service = _organization_service()
    try:
        async with session_factory() as session:
            first = await service.ensure_test_api_key(
                session,
                plaintext_key="local-pr-shared-prefix-owner",
            )
            second = await service.ensure_test_api_key(
                session,
                plaintext_key="local-pr-shared-prefix-other-org",
            )
            assert first is not None
            assert second is not None
            assert first.organization_id != second.organization_id

            suffix = hashlib.sha256(b"local-pr-shared-prefix-owner").hexdigest()[:12]
            record = (
                await session.execute(
                    select(OrganizationApiKey).where(
                        OrganizationApiKey.id == f"oak_test_{suffix}"
                    )
                )
            ).scalar_one()
            record.revoked_at = datetime.now(tz=UTC)
            await session.commit()

            revived = await service.ensure_test_api_key(
                session,
                plaintext_key="local-pr-shared-prefix-owner",
            )
            assert revived is not None
            assert revived.organization_id == first.organization_id
            await session.refresh(record)
            assert record.revoked_at is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_pre_gating_grant_is_stamped_when_owner_switches_to_gmail() -> None:
    engine, session_factory = await build_sqlite_engine_and_factory()
    service = _organization_service()
    try:
        async with session_factory() as session:
            # A pre-gating account: non-gmail email, grant without an inbox key.
            user = User(
                id="usr_pre_gating",
                supabase_user_id="sup_pre_gating",
                email="oldtimer@corp.example",
            )
            session.add(user)
            await session.flush()
            organization = Organization(
                id="org_pre_gating",
                name="Oldtimer Personal",
                slug="oldtimer-personal",
                created_by_user_id=user.id,
                personal_owner_user_id=user.id,
            )
            session.add(organization)
            session.add(
                OrganizationMembership(
                    organization_id="org_pre_gating",
                    user_id=user.id,
                    role=OrganizationRole.OWNER,
                )
            )
            session.add(
                OrganizationCreditGrant(
                    id="ocg_pre_gating",
                    organization_id="org_pre_gating",
                    amount_usd=10,
                    grant_kind="trial",
                    source_type="system",
                    source_id="initial_trial",
                )
            )
            await session.commit()

        async with session_factory() as session:
            # The owner switches to a verified gmail address and logs in.
            await service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_pre_gating",
                    email="old.timer@gmail.com",
                    email_verified=True,
                ),
            )
            stamped_key = await session.scalar(
                select(OrganizationCreditGrant.trial_email_key).where(
                    OrganizationCreditGrant.id == "ocg_pre_gating"
                )
            )

        async with session_factory() as session:
            alias_grants = await _bootstrap_and_count_personal_grants(
                service,
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_pre_gating_alias",
                    email="oldtimer+again@gmail.com",
                    email_verified=True,
                ),
            )
    finally:
        await engine.dispose()

    assert stamped_key == "oldtimer@gmail.com"
    assert alias_grants == 0
