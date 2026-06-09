"""Application services for organization, membership, and API key management."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import hashlib
import secrets

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import (
    BootstrapUserRequest,
    BootstrapUserResponse,
    CreateOrganizationApiKeyRequest,
    CreateOrganizationRequest,
    EnsureManagedCliApiKeyRequest,
    InviteOrganizationMemberRequest,
    IssuedOrganizationApiKey,
    OrganizationApiKeySummary,
    OrganizationInvitationSummary,
    OrganizationMemberSummary,
    OrganizationSummary,
)
from agent_host.db import (
    Agent,
    Organization,
    OrganizationApiKey,
    OrganizationCreditGrant,
    OrganizationInvitation,
    OrganizationMembership,
    User,
)
from agent_host.domain import (
    OrganizationApiKeyKind,
    OrganizationRole,
    UserAccessStatus,
    generate_prefixed_id,
    slugify_name,
)
from agent_host.observability import (
    ORGANIZATION_GROUP_TYPE,
    capture_async as capture_event,
    group_identify_async as group_identify,
    identify_user_async as identify_user,
    should_identify_organization,
    should_identify_user,
)

from agent_host.contracts.helpers.datetimes import normalize_utc
from .admin import ADMIN_EMAILS
from .constants import (
    DEFAULT_ORGANIZATION_TRIAL_CREDIT_EXPIRATION_DAYS,
    DEFAULT_ORGANIZATION_TRIAL_CREDIT_USD,
)
from .errors import (
    OrganizationAccessError,
    OrganizationApiKeyNotFoundError,
    OrganizationInvitationEmailError,
    OrganizationInvitationError,
    OrganizationMembershipLimitExceededError,
    OrganizationNotFoundError,
    OrganizationPermissionError,
)
from .invitation_emails import (
    OrganizationInvitationEmail,
    OrganizationInvitationEmailSender,
)

MAX_ACTIVE_ORGANIZATION_MEMBERSHIPS_PER_USER = 5
SUPPORTED_API_KEY_SCOPES = {"platform", "routing"}
PLATFORM_API_KEY_SCOPES = ("platform",)
ROUTING_API_KEY_SCOPE = "routing"


@dataclass(frozen=True, slots=True)
class AuthenticatedOrganizationApiKey:
    """Resolved auth context for one presented org API key."""

    organization_id: str
    api_key_id: str
    created_by_user_id: str
    created_for_user_id: str | None
    scopes: tuple[str, ...]

    @property
    def effective_user_id(self) -> str:
        """Return the user who should be attributed to events for this key.

        Prefers `created_for_user_id` (set for per-user CLI keys) and falls
        back to `created_by_user_id` (the key's creator), which is always set.
        """
        return self.created_for_user_id or self.created_by_user_id


class OrganizationService:
    """Own user bootstrap, organization membership, and org API key flows."""

    def __init__(
        self,
        *,
        invitation_email_sender: OrganizationInvitationEmailSender,
        auto_approve_new_users: bool = False,
    ) -> None:
        self._invitation_email_sender = invitation_email_sender
        self._auto_approve_new_users = auto_approve_new_users

    async def bootstrap_user(
        self,
        session: AsyncSession,
        request: BootstrapUserRequest,
    ) -> BootstrapUserResponse:
        """Upsert a Supabase-authenticated user and ensure a first org exists."""
        normalized_email = _normalize_email(request.email)
        is_admin = normalized_email in ADMIN_EMAILS
        user, is_new_user = await self._upsert_user(
            session,
            supabase_user_id=request.supabase_user_id,
            email=normalized_email,
            display_name=request.display_name,
        )
        if is_admin or (is_new_user and self._auto_approve_new_users):
            self._approve_user_access(
                user,
                granted_by_user_id=None,
                granted_at=datetime.now(tz=UTC),
            )

        organizations: list[OrganizationSummary] = []
        if user.access_status == UserAccessStatus.APPROVED:
            organizations = await self._ensure_user_has_initial_organization(
                session,
                user,
            )
        await session.commit()
        primary_org_id = organizations[0].id if organizations else None
        await identify_user(
            user_id=user.id,
            email=user.email,
            display_name=user.display_name,
        )
        for org in organizations:
            await group_identify(
                group_type=ORGANIZATION_GROUP_TYPE,
                group_key=org.id,
                properties={"name": org.name, "slug": org.slug},
            )
        await capture_event(
            "user.logged_in",
            distinct_id=user.id,
            organization_id=primary_org_id,
            properties={
                "is_new_user": is_new_user,
                "email_domain": _email_domain(user.email),
            },
        )
        return BootstrapUserResponse(
            user_id=user.id,
            email=user.email,
            display_name=user.display_name,
            access_status=user.access_status,
            organizations=tuple(organizations),
            is_admin=is_admin,
        )

    async def sync_posthog_identity(
        self,
        session: AsyncSession,
        *,
        user_id: str | None,
        organization_id: str | None,
    ) -> None:
        """Refresh PostHog person / group properties for the caller.

        Best-effort and TTL-cached per process so every authenticated request
        can call this without hammering the DB or PostHog. Events captured
        under these distinct IDs will then carry email / display name / org
        name / slug in PostHog, instead of showing as bare prefixed IDs.
        """
        user_id = user_id if user_id and should_identify_user(user_id) else None
        organization_id = (
            organization_id
            if organization_id and should_identify_organization(organization_id)
            else None
        )
        if user_id is None and organization_id is None:
            return
        if user_id is not None:
            user = await session.get(User, user_id)
            if user is not None:
                await identify_user(
                    user_id=user.id,
                    email=user.email,
                    display_name=user.display_name,
                )
        if organization_id is not None:
            organization = await session.get(Organization, organization_id)
            if organization is not None:
                await group_identify(
                    group_type=ORGANIZATION_GROUP_TYPE,
                    group_key=organization.id,
                    properties={
                        "name": organization.name,
                        "slug": organization.slug,
                    },
                )

    async def require_user_id(
        self,
        session: AsyncSession,
        *,
        supabase_user_id: str,
    ) -> str:
        """Resolve the local user ID for a verified Supabase subject."""
        result = await session.execute(
            select(User.id).where(User.supabase_user_id == supabase_user_id)
        )
        user_id = result.scalar_one_or_none()
        if user_id is None:
            raise OrganizationAccessError(
                "User has not been bootstrapped yet. Call POST /v1/me/bootstrap first."
            )
        return user_id

    async def require_approved_user_id(
        self,
        session: AsyncSession,
        *,
        supabase_user_id: str,
    ) -> str:
        """Resolve the local user ID and require platform access approval."""
        result = await session.execute(
            select(User.id, User.access_status).where(
                User.supabase_user_id == supabase_user_id
            )
        )
        row = result.one_or_none()
        if row is None:
            raise OrganizationAccessError(
                "User has not been bootstrapped yet. Call POST /v1/me/bootstrap first."
            )
        if row.access_status != UserAccessStatus.APPROVED:
            raise OrganizationAccessError(
                "Your account is on the waitlist. An admin must grant access before you can use Dari."
            )
        return row.id

    async def grant_user_access(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        granted_by_user_id: str,
    ) -> None:
        """Approve one bootstrapped user and ensure its initial organization."""
        user = await session.get(User, user_id)
        if user is None:
            raise LookupError(f"Unknown user {user_id!r}.")
        self._approve_user_access(
            user,
            granted_by_user_id=granted_by_user_id,
            granted_at=datetime.now(tz=UTC),
        )
        await self._ensure_user_has_initial_organization(session, user)
        await session.commit()

    async def revoke_user_access(
        self,
        session: AsyncSession,
        *,
        user_id: str,
    ) -> None:
        """Move one non-admin user back to pending access and revoke CLI keys."""
        user = await session.get(User, user_id)
        if user is None:
            raise LookupError(f"Unknown user {user_id!r}.")
        if user.email.strip().lower() in ADMIN_EMAILS:
            raise PermissionError("Platform admin access cannot be revoked.")

        user.access_status = UserAccessStatus.PENDING
        user.access_granted_at = None
        user.access_granted_by_user_id = None

        now = datetime.now(tz=UTC)
        result = await session.execute(
            select(OrganizationApiKey).where(
                OrganizationApiKey.created_for_user_id == user_id,
                OrganizationApiKey.key_kind == OrganizationApiKeyKind.MANAGED_CLI,
                OrganizationApiKey.revoked_at.is_(None),
            )
        )
        for api_key in result.scalars():
            api_key.revoked_at = now
        await session.commit()

    async def list_organizations(
        self,
        session: AsyncSession,
        user_id: str,
    ) -> list[OrganizationSummary]:
        """List organizations the given user belongs to."""
        result = await session.execute(
            select(OrganizationMembership, Organization)
            .join(
                Organization,
                Organization.id == OrganizationMembership.organization_id,
            )
            .where(
                OrganizationMembership.user_id == user_id,
                Organization.deleted_at.is_(None),
            )
            .order_by(Organization.created_at.asc(), Organization.id.asc())
        )
        return [
            self._build_organization_summary(organization, membership.role)
            for membership, organization in result.all()
        ]

    async def get_organization(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
    ) -> OrganizationSummary:
        """Return one organization visible to a member or platform admin."""
        organization = await self._require_organization(session, organization_id)
        membership = await self.require_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        return self._build_organization_summary(organization, membership.role)

    async def require_membership(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
        user_id: str,
    ) -> OrganizationMembership:
        """Require that a user belongs to an active organization.

        Platform admins may access any active organization from the dashboard
        without creating a real organization_memberships row. In that case we
        return an unsaved ADMIN-role membership shim so callers can continue to
        use the existing role checks without confusing platform access with
        ownership.
        """
        await self._require_organization(session, organization_id)
        membership = await session.get(
            OrganizationMembership,
            {"organization_id": organization_id, "user_id": user_id},
        )
        if membership is not None:
            return membership
        if await _is_platform_admin_user(session, user_id=user_id):
            return _build_platform_admin_membership(
                organization_id=organization_id,
                user_id=user_id,
            )
        raise OrganizationAccessError(
            f"User {user_id!r} cannot access organization {organization_id!r}."
        )

    async def delete_organization(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
    ) -> OrganizationSummary:
        """Soft-delete one organization. Owner only. Idempotent.

        Cascades: all non-deleted agents in the organization are soft-deleted
        in the same transaction so their hosted sessions stop accepting new
        messages.
        """
        organization, membership = await _require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
            include_deleted=True,
        )
        if membership.role != OrganizationRole.OWNER:
            raise OrganizationPermissionError(
                f"User {user_id!r} cannot delete organization {organization_id!r}."
            )
        if organization.personal_owner_user_id is not None:
            raise OrganizationPermissionError(
                "Personal organizations cannot be deleted."
            )
        now = datetime.now(tz=UTC)
        if organization.deleted_at is None:
            organization.deleted_at = now
            await session.execute(
                update(Agent)
                .where(
                    Agent.organization_id == organization_id,
                    Agent.deleted_at.is_(None),
                )
                .values(deleted_at=now)
            )
            await session.commit()
        return self._build_organization_summary(organization, membership.role)

    async def create_organization(
        self,
        session: AsyncSession,
        request: CreateOrganizationRequest,
        *,
        user_id: str,
    ) -> OrganizationSummary:
        """Create a new organization and owner membership."""
        user = await self._require_user(session, user_id)
        await self._ensure_user_can_join_another_organization(session, user_id=user.id)
        organization = await self._create_organization_record(
            session,
            name=request.name,
            created_by_user_id=user.id,
            membership_role=OrganizationRole.OWNER,
            membership_user_id=user.id,
        )
        await session.commit()
        return self._build_organization_summary(organization, OrganizationRole.OWNER)

    async def list_members(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
    ) -> list[OrganizationMemberSummary]:
        """Return all members of one accessible organization."""
        await self.require_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        result = await session.execute(
            select(OrganizationMembership, User)
            .join(User, User.id == OrganizationMembership.user_id)
            .where(OrganizationMembership.organization_id == organization_id)
            .order_by(OrganizationMembership.created_at.asc(), User.id.asc())
        )
        return [
            OrganizationMemberSummary(
                user_id=member_user.id,
                email=member_user.email,
                display_name=member_user.display_name,
                role=membership.role,
                created_at=normalize_utc(membership.created_at),
            )
            for membership, member_user in result.all()
        ]

    async def invite_member(
        self,
        session: AsyncSession,
        organization_id: str,
        request: InviteOrganizationMemberRequest,
        *,
        user_id: str,
    ) -> OrganizationInvitationSummary:
        """Create or return a pending organization invitation."""
        organization, _membership = await _require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        inviter = await self._require_user(session, user_id)
        normalized_email = _normalize_email(request.email)
        existing_user = await self._get_user_by_email(session, normalized_email)
        if existing_user is not None:
            membership = await session.get(
                OrganizationMembership,
                {"organization_id": organization_id, "user_id": existing_user.id},
            )
            if membership is not None:
                raise OrganizationInvitationError(
                    f"{normalized_email!r} is already a member of {organization_id!r}."
                )

        result = await session.execute(
            select(OrganizationInvitation)
            .where(
                OrganizationInvitation.organization_id == organization_id,
                OrganizationInvitation.email == normalized_email,
                OrganizationInvitation.accepted_at.is_(None),
                OrganizationInvitation.revoked_at.is_(None),
            )
            .order_by(OrganizationInvitation.created_at.desc())
        )
        invitation = result.scalar_one_or_none()
        created_invitation = invitation is None
        previous_role: OrganizationRole | None = None
        if invitation is None:
            invitation = OrganizationInvitation(
                id=generate_prefixed_id("oinv"),
                organization_id=organization_id,
                email=normalized_email,
                role=request.role,
                invited_by_user_id=user_id,
            )
            session.add(invitation)
        elif invitation.role != request.role:
            previous_role = invitation.role
            invitation.role = request.role
        await session.flush()
        summary = self._build_invitation_summary(invitation)
        email = OrganizationInvitationEmail(
            invitation_id=invitation.id,
            email=invitation.email,
            role=invitation.role,
            organization_id=organization.id,
            organization_name=organization.name,
            organization_slug=organization.slug,
            invited_by_user_id=inviter.id,
            invited_by_email=inviter.email,
            invited_by_display_name=inviter.display_name,
        )
        await session.commit()

        try:
            await self._invitation_email_sender.send_organization_invitation(email)
        except OrganizationInvitationEmailError:
            await self._compensate_failed_invitation_email(
                session,
                invitation_id=invitation.id,
                delete_invitation=created_invitation,
                previous_role=previous_role,
            )
            raise
        return summary

    async def _compensate_failed_invitation_email(
        self,
        session: AsyncSession,
        *,
        invitation_id: str,
        delete_invitation: bool,
        previous_role: OrganizationRole | None,
    ) -> None:
        try:
            invitation = await session.get(OrganizationInvitation, invitation_id)
            if (
                invitation is not None
                and invitation.accepted_at is None
                and invitation.revoked_at is None
            ):
                if delete_invitation:
                    await session.delete(invitation)
                elif previous_role is not None:
                    invitation.role = previous_role
            await session.commit()
        except Exception:
            await session.rollback()

    async def accept_invitation(
        self,
        session: AsyncSession,
        invitation_id: str,
        *,
        user_id: str,
    ) -> OrganizationSummary:
        """Accept one pending invitation for the authenticated user's email."""
        user = await self._require_user(session, user_id)
        invitation = await session.get(OrganizationInvitation, invitation_id)
        if (
            invitation is None
            or invitation.revoked_at is not None
            or invitation.accepted_at is not None
        ):
            raise OrganizationInvitationError("Invitation is no longer available.")
        if invitation.email != user.email:
            raise OrganizationInvitationError(
                "Invitation email does not match the authenticated user."
            )
        organization = await self._require_organization(
            session,
            invitation.organization_id,
        )
        existing_membership = await session.get(
            OrganizationMembership,
            {"organization_id": organization.id, "user_id": user.id},
        )
        if existing_membership is not None:
            invitation.accepted_at = datetime.now(tz=UTC)
            await session.commit()
            return self._build_organization_summary(
                organization,
                existing_membership.role,
            )

        await self._ensure_user_can_join_another_organization(session, user_id=user.id)
        membership = OrganizationMembership(
            organization_id=organization.id,
            user_id=user.id,
            role=invitation.role,
        )
        session.add(membership)
        invitation.accepted_at = datetime.now(tz=UTC)
        await session.commit()
        return self._build_organization_summary(organization, membership.role)

    async def list_api_keys(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
    ) -> list[OrganizationApiKeySummary]:
        """List org API keys for admins and owners."""
        await _require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        result = await session.execute(
            select(OrganizationApiKey)
            .where(OrganizationApiKey.organization_id == organization_id)
            .order_by(
                OrganizationApiKey.created_at.desc(),
                OrganizationApiKey.id.desc(),
            )
        )
        return [self._build_api_key_summary(record) for record in result.scalars()]

    async def create_api_key(
        self,
        session: AsyncSession,
        organization_id: str,
        request: CreateOrganizationApiKeyRequest,
        *,
        user_id: str,
    ) -> IssuedOrganizationApiKey:
        """Create a new manual org API key."""
        await _require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        issued = self._build_api_key_record(
            organization_id=organization_id,
            label=request.label.strip(),
            key_kind=OrganizationApiKeyKind.MANUAL,
            created_by_user_id=user_id,
            created_for_user_id=None,
            device_name=None,
            expires_at=request.expires_at,
            scopes=_normalize_api_key_scopes(request.scopes),
        )
        session.add(issued.record)
        await session.commit()
        return IssuedOrganizationApiKey(
            api_key=issued.plaintext_key,
            metadata=self._build_api_key_summary(issued.record),
        )

    async def ensure_managed_cli_api_key(
        self,
        session: AsyncSession,
        organization_id: str,
        request: EnsureManagedCliApiKeyRequest,
        *,
        user_id: str,
    ) -> IssuedOrganizationApiKey:
        """Rotate the caller's per-org managed CLI key and return the new secret."""
        await self.require_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        device_name = _optional_string(request.device_name)
        now = datetime.now(tz=UTC)
        result = await session.execute(
            select(OrganizationApiKey).where(
                OrganizationApiKey.organization_id == organization_id,
                OrganizationApiKey.created_for_user_id == user_id,
                OrganizationApiKey.key_kind == OrganizationApiKeyKind.MANAGED_CLI,
                OrganizationApiKey.revoked_at.is_(None),
            )
        )
        for existing in result.scalars():
            existing.revoked_at = now

        issued = self._build_api_key_record(
            organization_id=organization_id,
            label=(
                f"Managed CLI ({device_name})"
                if device_name is not None
                else "Managed CLI"
            ),
            key_kind=OrganizationApiKeyKind.MANAGED_CLI,
            created_by_user_id=user_id,
            created_for_user_id=user_id,
            device_name=device_name,
            expires_at=None,
            scopes=PLATFORM_API_KEY_SCOPES,
        )
        session.add(issued.record)
        await session.commit()
        return IssuedOrganizationApiKey(
            api_key=issued.plaintext_key,
            metadata=self._build_api_key_summary(issued.record),
        )

    async def revoke_api_key(
        self,
        session: AsyncSession,
        organization_id: str,
        api_key_id: str,
        *,
        user_id: str,
    ) -> OrganizationApiKeySummary:
        """Revoke one org API key."""
        await _require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        record = await session.get(OrganizationApiKey, api_key_id)
        if record is None or record.organization_id != organization_id:
            raise OrganizationApiKeyNotFoundError(
                f"Unknown organization API key {api_key_id!r}."
            )
        if record.revoked_at is None:
            record.revoked_at = datetime.now(tz=UTC)
            await session.commit()
        return self._build_api_key_summary(record)

    async def authenticate_api_key(
        self,
        session: AsyncSession,
        *,
        plaintext_key: str,
        required_scope: str | None = "platform",
        organization_id: str | None = None,
    ) -> AuthenticatedOrganizationApiKey | None:
        """Resolve and mark usage for one presented org API key."""
        key_hash = hashlib.sha256(plaintext_key.encode("utf-8")).hexdigest()
        result = await session.execute(
            select(OrganizationApiKey).where(OrganizationApiKey.key_hash == key_hash)
        )
        record = result.scalar_one_or_none()
        if record is None:
            return None
        now = datetime.now(tz=UTC)
        if record.revoked_at is not None:
            return None
        if record.expires_at is not None and normalize_utc(record.expires_at) <= now:
            return None
        scopes = _normalize_api_key_scopes(record.scopes)
        if required_scope is not None and required_scope not in scopes:
            return None
        if organization_id is not None and record.organization_id != organization_id:
            return None
        organization = await session.get(Organization, record.organization_id)
        if organization is None or organization.deleted_at is not None:
            return None
        effective_user = await session.get(
            User, record.created_for_user_id or record.created_by_user_id
        )
        if (
            effective_user is None
            or effective_user.access_status != UserAccessStatus.APPROVED
        ):
            return None
        record.last_used_at = now
        await session.commit()
        return AuthenticatedOrganizationApiKey(
            organization_id=record.organization_id,
            api_key_id=record.id,
            created_by_user_id=record.created_by_user_id,
            created_for_user_id=record.created_for_user_id,
            scopes=scopes,
        )

    async def ensure_test_api_key(
        self,
        session: AsyncSession,
        *,
        plaintext_key: str,
    ) -> AuthenticatedOrganizationApiKey:
        """Provision a synthetic org/API key for hermetic API tests."""
        suffix = hashlib.sha256(plaintext_key.encode("utf-8")).hexdigest()[:12]
        email = f"{suffix}@example.test"
        user = await self._get_user_by_email(session, email)
        if user is None:
            user = User(
                id=generate_prefixed_id("usr"),
                supabase_user_id=f"test-{suffix}",
                email=email,
                display_name=f"Test {suffix}",
            )
            session.add(user)
            await session.flush()
        organization = await session.get(Organization, f"org_test_{suffix}")
        is_new_org = organization is None
        if organization is None:
            organization = Organization(
                id=f"org_test_{suffix}",
                name=f"Test Org {suffix}",
                slug=f"test-org-{suffix}",
                created_by_user_id=user.id,
            )
            session.add(organization)
            session.add(
                OrganizationMembership(
                    organization_id=organization.id,
                    user_id=user.id,
                    role=OrganizationRole.OWNER,
                )
            )
            self._add_initial_trial_credit_grant(
                session,
                organization_id=organization.id,
                created_by_user_id=user.id,
            )
            await session.flush()

        key_hash = hashlib.sha256(plaintext_key.encode("utf-8")).hexdigest()
        result = await session.execute(
            select(OrganizationApiKey).where(OrganizationApiKey.key_hash == key_hash)
        )
        record = result.scalar_one_or_none()
        if record is None:
            record = OrganizationApiKey(
                id=f"oak_test_{suffix}",
                organization_id=organization.id,
                label=f"Test Key {suffix}",
                key_prefix=plaintext_key[: min(len(plaintext_key), 16)],
                key_hash=key_hash,
                key_kind=OrganizationApiKeyKind.MANUAL,
                scopes=["platform", "routing"],
                created_by_user_id=user.id,
            )
            session.add(record)
        record.scopes = ["platform", "routing"]
        record.revoked_at = None
        record.expires_at = None
        record.last_used_at = datetime.now(tz=UTC)
        await session.commit()
        if is_new_org:
            await capture_event(
                "api_key.provisioned",
                distinct_id=user.id,
                organization_id=organization.id,
                properties={
                    "is_test": True,
                },
            )
        return AuthenticatedOrganizationApiKey(
            organization_id=organization.id,
            api_key_id=record.id,
            created_by_user_id=record.created_by_user_id,
            created_for_user_id=record.created_for_user_id,
            scopes=tuple(record.scopes),
        )

    async def _ensure_user_has_initial_organization(
        self,
        session: AsyncSession,
        user: User,
    ) -> list[OrganizationSummary]:
        organizations = await self.list_organizations(session, user.id)
        if organizations:
            return organizations
        await self._create_personal_organization(session, user)
        return await self.list_organizations(session, user.id)

    async def _create_personal_organization(
        self,
        session: AsyncSession,
        user: User,
    ) -> Organization:
        base_name = user.display_name or user.email.split("@", 1)[0]
        return await self._create_organization_record(
            session,
            name=f"{base_name} Personal",
            created_by_user_id=user.id,
            membership_role=OrganizationRole.OWNER,
            membership_user_id=user.id,
            personal_owner_user_id=user.id,
        )

    async def _ensure_user_can_join_another_organization(
        self,
        session: AsyncSession,
        *,
        user_id: str,
    ) -> None:
        active_count = await self._count_active_organization_memberships(
            session,
            user_id=user_id,
        )
        if active_count >= MAX_ACTIVE_ORGANIZATION_MEMBERSHIPS_PER_USER:
            raise OrganizationMembershipLimitExceededError(
                "Users can belong to at most "
                f"{MAX_ACTIVE_ORGANIZATION_MEMBERSHIPS_PER_USER} active organizations."
            )

    async def _count_active_organization_memberships(
        self,
        session: AsyncSession,
        *,
        user_id: str,
    ) -> int:
        count = await session.scalar(
            select(func.count())
            .select_from(OrganizationMembership)
            .join(
                Organization, Organization.id == OrganizationMembership.organization_id
            )
            .where(
                OrganizationMembership.user_id == user_id,
                Organization.deleted_at.is_(None),
            )
        )
        return int(count or 0)

    async def _create_organization_record(
        self,
        session: AsyncSession,
        *,
        name: str,
        created_by_user_id: str,
        membership_role: OrganizationRole,
        membership_user_id: str,
        personal_owner_user_id: str | None = None,
    ) -> Organization:
        organization = Organization(
            id=generate_prefixed_id("org"),
            name=name.strip(),
            slug=await self._allocate_unique_slug(session, name),
            created_by_user_id=created_by_user_id,
            personal_owner_user_id=personal_owner_user_id,
        )
        session.add(organization)
        await session.flush()
        session.add(
            OrganizationMembership(
                organization_id=organization.id,
                user_id=membership_user_id,
                role=membership_role,
            )
        )
        if personal_owner_user_id is not None:
            self._add_initial_trial_credit_grant(
                session,
                organization_id=organization.id,
                created_by_user_id=created_by_user_id,
            )
        await session.flush()
        return organization

    def _add_initial_trial_credit_grant(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
        created_by_user_id: str,
    ) -> None:
        session.add(
            OrganizationCreditGrant(
                id=generate_prefixed_id("ocg"),
                organization_id=organization_id,
                amount_usd=DEFAULT_ORGANIZATION_TRIAL_CREDIT_USD,
                grant_kind="trial",
                source_type="system",
                source_id="initial_trial",
                note="Initial trial credits",
                created_by_user_id=created_by_user_id,
                expires_at=datetime.now(tz=UTC)
                + timedelta(days=DEFAULT_ORGANIZATION_TRIAL_CREDIT_EXPIRATION_DAYS),
            )
        )

    async def _allocate_unique_slug(
        self,
        session: AsyncSession,
        name: str,
    ) -> str:
        base_slug = slugify_name(name)
        slug = base_slug
        suffix = 2
        while await session.scalar(
            select(Organization.id).where(Organization.slug == slug).limit(1)
        ):
            slug = f"{base_slug}-{suffix}"
            suffix += 1
        return slug

    async def _upsert_user(
        self,
        session: AsyncSession,
        *,
        supabase_user_id: str,
        email: str,
        display_name: str | None,
    ) -> tuple[User, bool]:
        # Atomic upsert keyed on supabase_user_id so two parallel bootstraps
        # for the same Supabase user can't both INSERT and trip the unique
        # index. RETURNING `User.id == new_id` lets us tell whether the
        # insert won (new user) or the conflict path won (existing user).
        new_id = generate_prefixed_id("usr")
        bind = session.get_bind()
        insert_fn = sqlite_insert if bind.dialect.name == "sqlite" else pg_insert
        stmt = (
            insert_fn(User)
            .values(
                id=new_id,
                supabase_user_id=supabase_user_id,
                email=email,
                display_name=display_name,
            )
            .on_conflict_do_update(
                index_elements=[User.supabase_user_id],
                set_={"email": email, "display_name": display_name},
            )
            .returning(User.id, (User.id == new_id).label("is_new_user"))
        )
        row = (await session.execute(stmt)).one()
        user = await session.get(User, row.id, populate_existing=True)
        if user is None:
            raise RuntimeError(f"Upserted user {row.id!r} could not be loaded.")
        return user, bool(row.is_new_user)

    @staticmethod
    def _approve_user_access(
        user: User,
        *,
        granted_by_user_id: str | None,
        granted_at: datetime,
    ) -> None:
        if user.access_status == UserAccessStatus.APPROVED:
            return
        user.access_status = UserAccessStatus.APPROVED
        user.access_granted_at = granted_at
        user.access_granted_by_user_id = granted_by_user_id

    async def _get_user_by_email(
        self,
        session: AsyncSession,
        email: str,
    ) -> User | None:
        result = await session.execute(select(User).where(User.email == email))
        return result.scalar_one_or_none()

    async def _require_user(
        self,
        session: AsyncSession,
        user_id: str,
    ) -> User:
        user = await session.get(User, user_id)
        if user is None:
            raise OrganizationAccessError(f"Unknown user {user_id!r}.")
        return user

    async def _require_organization(
        self,
        session: AsyncSession,
        organization_id: str,
    ) -> Organization:
        organization = await session.get(Organization, organization_id)
        if organization is None or organization.deleted_at is not None:
            raise OrganizationNotFoundError(
                f"Unknown organization {organization_id!r}."
            )
        return organization

    @staticmethod
    def _build_organization_summary(
        organization: Organization,
        role: OrganizationRole,
    ) -> OrganizationSummary:
        return OrganizationSummary(
            id=organization.id,
            name=organization.name,
            slug=organization.slug,
            role=role,
            created_at=normalize_utc(organization.created_at),
            outstanding_message_limit=organization.outstanding_message_limit,
            is_personal=organization.personal_owner_user_id is not None,
        )

    @staticmethod
    def _build_invitation_summary(
        invitation: OrganizationInvitation,
    ) -> OrganizationInvitationSummary:
        return OrganizationInvitationSummary(
            id=invitation.id,
            email=invitation.email,
            role=invitation.role,
            created_at=normalize_utc(invitation.created_at),
            accepted_at=normalize_utc(invitation.accepted_at),
            revoked_at=normalize_utc(invitation.revoked_at),
        )

    @staticmethod
    def _build_api_key_summary(
        record: OrganizationApiKey,
    ) -> OrganizationApiKeySummary:
        return OrganizationApiKeySummary(
            id=record.id,
            label=record.label,
            key_prefix=record.key_prefix,
            key_kind=record.key_kind,
            scopes=tuple(record.scopes),
            created_by_user_id=record.created_by_user_id,
            created_for_user_id=record.created_for_user_id,
            device_name=record.device_name,
            created_at=normalize_utc(record.created_at),
            last_used_at=normalize_utc(record.last_used_at),
            expires_at=normalize_utc(record.expires_at),
            revoked_at=normalize_utc(record.revoked_at),
        )

    @staticmethod
    def _build_api_key_record(
        *,
        organization_id: str,
        label: str,
        key_kind: OrganizationApiKeyKind,
        created_by_user_id: str,
        created_for_user_id: str | None,
        device_name: str | None,
        expires_at: datetime | None,
        scopes: tuple[str, ...],
    ) -> "_IssuedApiKeyRecord":
        token = secrets.token_urlsafe(32)
        plaintext_key = f"dari_{token}"
        return _IssuedApiKeyRecord(
            plaintext_key=plaintext_key,
            record=OrganizationApiKey(
                id=generate_prefixed_id("oak"),
                organization_id=organization_id,
                label=label,
                key_prefix=plaintext_key[:16],
                key_hash=hashlib.sha256(plaintext_key.encode("utf-8")).hexdigest(),
                key_kind=key_kind,
                scopes=list(scopes),
                created_by_user_id=created_by_user_id,
                created_for_user_id=created_for_user_id,
                device_name=device_name,
                expires_at=expires_at,
            ),
        )


@dataclass(frozen=True, slots=True)
class _IssuedApiKeyRecord:
    """Internal API key record plus its plaintext secret."""

    plaintext_key: str
    record: OrganizationApiKey


def _normalize_email(value: str) -> str:
    normalized = value.strip().lower()
    if not normalized:
        raise ValueError("Email must be non-empty.")
    return normalized


def _email_domain(email: str) -> str | None:
    _, sep, domain = email.partition("@")
    return domain if sep and domain else None


def _normalize_api_key_scopes(scopes: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    normalized = tuple(dict.fromkeys(scope.strip().lower() for scope in scopes))
    if not normalized:
        raise ValueError("At least one API key scope is required.")
    unsupported = [
        scope for scope in normalized if scope not in SUPPORTED_API_KEY_SCOPES
    ]
    if unsupported:
        raise ValueError(f"Unsupported API key scope {unsupported[0]!r}.")
    return normalized


def _optional_string(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


async def _is_platform_admin_user(session: AsyncSession, *, user_id: str) -> bool:
    result = await session.execute(select(User.email).where(User.id == user_id))
    email = result.scalar_one_or_none()
    return email is not None and email.strip().lower() in ADMIN_EMAILS


def _build_platform_admin_membership(
    *,
    organization_id: str,
    user_id: str,
) -> OrganizationMembership:
    return OrganizationMembership(
        organization_id=organization_id,
        user_id=user_id,
        role=OrganizationRole.ADMIN,
    )


async def _require_admin_membership(
    session: AsyncSession,
    *,
    organization_id: str,
    user_id: str,
    include_deleted: bool = False,
) -> tuple[Organization, OrganizationMembership]:
    organization = await session.get(Organization, organization_id)
    if organization is None:
        raise OrganizationNotFoundError(f"Unknown organization {organization_id!r}.")
    if not include_deleted and organization.deleted_at is not None:
        raise OrganizationNotFoundError(f"Unknown organization {organization_id!r}.")

    membership = await session.get(
        OrganizationMembership,
        {"organization_id": organization_id, "user_id": user_id},
    )
    if membership is None:
        if await _is_platform_admin_user(session, user_id=user_id):
            return organization, _build_platform_admin_membership(
                organization_id=organization_id,
                user_id=user_id,
            )
        raise OrganizationAccessError(
            f"User {user_id!r} cannot access organization {organization_id!r}."
        )
    if membership.role not in {OrganizationRole.OWNER, OrganizationRole.ADMIN}:
        raise OrganizationPermissionError(
            f"User {user_id!r} cannot manage organization {organization_id!r}."
        )
    return organization, membership
