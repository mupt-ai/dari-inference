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
from sqlalchemy.orm import aliased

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
    OrganizationSummary,
    SetOrganizationApiKeyAttributionRequest,
    UpdateOrganizationRequest,
)
from agent_host.db import (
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
    TRIAL_CREDIT_ELIGIBLE_EMAIL_DOMAINS,
)
from .initial_router import create_initial_router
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
from .organization_role_policy import require_invitation_role_permission

MAX_ACTIVE_ORGANIZATION_MEMBERSHIPS_PER_USER = 5
API_KEY_TYPE_MANAGEMENT = "management"
API_KEY_TYPE_ROUTING = "routing"
SUPPORTED_API_KEY_TYPES = {
    API_KEY_TYPE_MANAGEMENT,
    API_KEY_TYPE_ROUTING,
}
API_KEY_LAST_USED_REFRESH_INTERVAL = timedelta(minutes=1)


@dataclass(frozen=True, slots=True)
class AuthenticatedOrganizationApiKey:
    """Resolved auth context for one presented org API key.

    A key may be created for a user or administratively attributed to a user,
    but never both. Managed CLI keys use ``created_for_user_id``; manual keys
    use the mutable ``attributed_to_user_id`` assignment.
    """

    organization_id: str
    api_key_id: str
    created_by_user_id: str
    created_for_user_id: str | None
    attributed_to_user_id: str | None
    key_type: str

    @property
    def effective_user_id(self) -> str:
        """Return the user identity used by existing authenticated operations.

        Prefers `created_for_user_id` (set for per-user CLI keys) and falls
        back to `created_by_user_id` (the key's creator), which is always set.
        """
        return self.created_for_user_id or self.created_by_user_id

    @property
    def credential_user_id(self) -> str | None:
        """Return only an explicitly trusted user principal for credentials."""
        return self.created_for_user_id or self.attributed_to_user_id


class OrganizationService:
    """Own user bootstrap, organization membership, and org API key flows."""

    def __init__(
        self,
        *,
        invitation_email_sender: OrganizationInvitationEmailSender,
    ) -> None:
        self._invitation_email_sender = invitation_email_sender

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
        organizations = await self._ensure_user_has_initial_organization(
            session,
            user,
        )
        trial_credit_granted = False
        if _is_trial_credit_eligible(
            email=user.email,
            email_verified=request.email_verified,
        ):
            trial_credit_granted = await self._ensure_personal_org_trial_credit(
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
                "trial_credit_granted": trial_credit_granted,
            },
        )
        return BootstrapUserResponse(
            user_id=user.id,
            email=user.email,
            display_name=user.display_name,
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
        _organization, membership = await _require_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        return membership

    async def update_organization(
        self,
        session: AsyncSession,
        organization_id: str,
        request: UpdateOrganizationRequest,
        *,
        user_id: str,
    ) -> OrganizationSummary:
        """Update one organization's display name. Owner only."""
        organization, membership = await _require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        if membership.role != OrganizationRole.OWNER:
            raise OrganizationPermissionError(
                f"User {user_id!r} cannot update organization {organization_id!r}."
            )
        name = request.name.strip()
        if not name:
            raise ValueError("Organization name cannot be empty.")
        organization.name = name
        await session.commit()
        await group_identify(
            group_type=ORGANIZATION_GROUP_TYPE,
            group_key=organization.id,
            properties={"name": organization.name, "slug": organization.slug},
        )
        return self._build_organization_summary(organization, membership.role)

    async def delete_organization(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
    ) -> OrganizationSummary:
        """Soft-delete one organization. Owner only. Idempotent."""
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

    async def invite_member(
        self,
        session: AsyncSession,
        organization_id: str,
        request: InviteOrganizationMemberRequest,
        *,
        user_id: str,
    ) -> OrganizationInvitationSummary:
        """Create or return a pending organization invitation."""
        organization, actor_membership = await _require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        require_invitation_role_permission(
            actor_user_id=user_id,
            actor_role=actor_membership.role,
            invited_role=request.role,
        )
        inviter = await self._require_user(session, user_id)
        normalized_email = _normalize_email(request.email)
        existing_user = await self._get_user_by_email(session, normalized_email)
        if existing_user is not None:
            existing_membership = await session.get(
                OrganizationMembership,
                {"organization_id": organization_id, "user_id": existing_user.id},
            )
            if existing_membership is not None:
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
        if invitation is not None:
            require_invitation_role_permission(
                actor_user_id=user_id,
                actor_role=actor_membership.role,
                invited_role=invitation.role,
            )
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
        """Create a manual org API key initially attributed to its creator."""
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
            attributed_to_user_id=user_id,
            device_name=None,
            expires_at=request.expires_at,
            key_type=_validate_creatable_api_key_type(request.key_type),
        )
        session.add(issued.record)
        await session.commit()
        return IssuedOrganizationApiKey(
            api_key=issued.plaintext_key,
            metadata=self._build_api_key_summary(issued.record),
        )

    async def set_api_key_attribution(
        self,
        session: AsyncSession,
        organization_id: str,
        api_key_id: str,
        request: SetOrganizationApiKeyAttributionRequest,
        *,
        user_id: str,
    ) -> OrganizationApiKeySummary:
        """Assign or clear the team member administratively tied to one key."""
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
        if record.key_kind != OrganizationApiKeyKind.MANUAL:
            raise ValueError("Only manually created API keys can be attributed.")
        if record.revoked_at is not None:
            raise ValueError("Revoked API keys cannot be attributed.")

        if request.user_id is not None:
            if record.created_for_user_id is not None:
                raise ValueError(
                    "API keys created for a user cannot also be attributed to a teammate."
                )
            membership = await session.get(
                OrganizationMembership,
                {
                    "organization_id": organization_id,
                    "user_id": request.user_id,
                },
            )
            if membership is None:
                raise ValueError(
                    "The attributed user must be a current organization member."
                )

        record.attributed_to_user_id = request.user_id
        await session.commit()
        return self._build_api_key_summary(record)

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
            attributed_to_user_id=None,
            device_name=device_name,
            expires_at=None,
            key_type=API_KEY_TYPE_MANAGEMENT,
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
        required_key_type: str | None = API_KEY_TYPE_MANAGEMENT,
        organization_id: str | None = None,
        touch_last_used: bool = True,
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
        try:
            key_type = _validate_api_key_type(record.key_type)
            required = (
                None
                if required_key_type is None
                else _validate_api_key_type(required_key_type)
            )
        except ValueError:
            return None
        if required is not None and key_type != required:
            return None
        if organization_id is not None and record.organization_id != organization_id:
            return None
        organization = await session.get(Organization, record.organization_id)
        if organization is None or organization.deleted_at is not None:
            return None
        effective_user = await session.get(
            User, record.created_for_user_id or record.created_by_user_id
        )
        if effective_user is None:
            return None
        last_used_at = normalize_utc(record.last_used_at)
        if touch_last_used and (
            last_used_at is None
            or last_used_at < now - API_KEY_LAST_USED_REFRESH_INTERVAL
        ):
            record.last_used_at = now
            await session.commit()
        return AuthenticatedOrganizationApiKey(
            organization_id=record.organization_id,
            api_key_id=record.id,
            created_by_user_id=record.created_by_user_id,
            created_for_user_id=record.created_for_user_id,
            attributed_to_user_id=record.attributed_to_user_id,
            key_type=key_type,
        )

    async def ensure_test_api_key(
        self,
        session: AsyncSession,
        *,
        plaintext_key: str,
    ) -> AuthenticatedOrganizationApiKey | None:
        """Provision a synthetic org/API key for hermetic API tests.

        Returns None when the presented key already exists but was not
        created by this helper. Real keys that upstream authentication
        rejected (wrong type, revoked, expired) must never be adopted,
        mutated, or bound to a hash-derived synthetic organization.
        """
        key_hash = hashlib.sha256(plaintext_key.encode("utf-8")).hexdigest()
        suffix = key_hash[:12]
        result = await session.execute(
            select(OrganizationApiKey).where(OrganizationApiKey.key_hash == key_hash)
        )
        record = result.scalar_one_or_none()
        if record is not None and record.id != f"oak_test_{suffix}":
            return None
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
            await create_initial_router(
                session,
                organization_id=organization.id,
                created_by_user_id=user.id,
            )

        if record is None:
            record = OrganizationApiKey(
                id=f"oak_test_{suffix}",
                organization_id=organization.id,
                label=f"Test Key {suffix}",
                key_prefix=f"test_{suffix}",
                key_hash=key_hash,
                key_kind=OrganizationApiKeyKind.MANUAL,
                key_type=API_KEY_TYPE_MANAGEMENT,
                created_by_user_id=user.id,
            )
            session.add(record)
        record.key_type = API_KEY_TYPE_MANAGEMENT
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
            attributed_to_user_id=record.attributed_to_user_id,
            key_type=record.key_type,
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
        await session.flush()
        await create_initial_router(
            session,
            organization_id=organization.id,
            created_by_user_id=created_by_user_id,
        )
        return organization

    async def _ensure_personal_org_trial_credit(
        self,
        session: AsyncSession,
        user: User,
    ) -> bool:
        """Grant the one-time trial credit to an eligible user's personal org.

        Runs on every bootstrap so users who become eligible after their first
        login (e.g. verify their email later) still receive the grant exactly
        once. Returns True only when a new grant was inserted.
        """
        personal_org_id = await session.scalar(
            select(Organization.id).where(
                Organization.personal_owner_user_id == user.id,
                Organization.deleted_at.is_(None),
            )
        )
        if personal_org_id is None:
            return False
        await _lock_trial_email_key(session, user.trial_email_key)
        existing_grant_id = await session.scalar(
            select(OrganizationCreditGrant.id)
            .where(
                OrganizationCreditGrant.organization_id == personal_org_id,
                OrganizationCreditGrant.source_type == "system",
                OrganizationCreditGrant.source_id == "initial_trial",
            )
            .limit(1)
        )
        if existing_grant_id is not None:
            await self._stamp_trial_grant_inbox_key(
                session,
                grant_id=existing_grant_id,
                trial_email_key=user.trial_email_key,
            )
            return False
        if await self._trial_credit_already_granted_to_alias(session, user):
            return False
        self._add_initial_trial_credit_grant(
            session,
            organization_id=personal_org_id,
            created_by_user_id=user.id,
            trial_email_key=user.trial_email_key,
        )
        return True

    async def _stamp_trial_grant_inbox_key(
        self,
        session: AsyncSession,
        *,
        grant_id: str,
        trial_email_key: str | None,
    ) -> None:
        """Retroactively burn the inbox for a grant issued before gating.

        Pre-gating grants to non-gmail accounts carry no inbox key; if the
        owner later switches to a verified gmail address, stamping their grant
        on login keeps alias accounts of that inbox from earning a second
        trial. Skipped when another grant already burned the key, so the
        partial unique index cannot be violated.
        """
        if trial_email_key is None:
            return
        other_grant = aliased(OrganizationCreditGrant)
        await session.execute(
            update(OrganizationCreditGrant)
            .where(
                OrganizationCreditGrant.id == grant_id,
                OrganizationCreditGrant.trial_email_key.is_(None),
                ~select(other_grant.id)
                .where(
                    other_grant.trial_email_key == trial_email_key,
                    other_grant.source_type == "system",
                    other_grant.source_id == "initial_trial",
                )
                .exists(),
            )
            .values(trial_email_key=trial_email_key)
        )

    async def _trial_credit_already_granted_to_alias(
        self,
        session: AsyncSession,
        user: User,
    ) -> bool:
        """Whether any account for the same physical inbox got the grant.

        Gmail delivers dot/plus alias variants to one inbox, so alias accounts
        can each pass real verification. The check reads the key stamped on the
        grant itself, so changing an account's email later cannot un-burn the
        inbox.
        """
        if user.trial_email_key is None:
            return False
        alias_grant_id = await session.scalar(
            select(OrganizationCreditGrant.id)
            .where(
                OrganizationCreditGrant.trial_email_key == user.trial_email_key,
                OrganizationCreditGrant.source_type == "system",
                OrganizationCreditGrant.source_id == "initial_trial",
            )
            .limit(1)
        )
        return alias_grant_id is not None

    def _add_initial_trial_credit_grant(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
        created_by_user_id: str,
        trial_email_key: str | None = None,
    ) -> None:
        session.add(
            OrganizationCreditGrant(
                id=generate_prefixed_id("ocg"),
                organization_id=organization_id,
                amount_usd=DEFAULT_ORGANIZATION_TRIAL_CREDIT_USD,
                grant_kind="trial",
                source_type="system",
                source_id="initial_trial",
                trial_email_key=trial_email_key,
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
        trial_email_key = _trial_email_key(email)
        stmt = (
            insert_fn(User)
            .values(
                id=new_id,
                supabase_user_id=supabase_user_id,
                email=email,
                display_name=display_name,
                trial_email_key=trial_email_key,
            )
            .on_conflict_do_update(
                index_elements=[User.supabase_user_id],
                set_={
                    "email": email,
                    "display_name": display_name,
                    "trial_email_key": trial_email_key,
                },
            )
            .returning(User.id, (User.id == new_id).label("is_new_user"))
        )
        row = (await session.execute(stmt)).one()
        user = await session.get(User, row.id, populate_existing=True)
        if user is None:
            raise RuntimeError(f"Upserted user {row.id!r} could not be loaded.")
        return user, bool(row.is_new_user)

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
            key_type=_validate_api_key_type(record.key_type),
            created_by_user_id=record.created_by_user_id,
            created_for_user_id=record.created_for_user_id,
            attributed_to_user_id=record.attributed_to_user_id,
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
        attributed_to_user_id: str | None,
        device_name: str | None,
        expires_at: datetime | None,
        key_type: str,
    ) -> "_IssuedApiKeyRecord":
        if created_for_user_id is not None and attributed_to_user_id is not None:
            raise ValueError(
                "API keys cannot be both created for a user and attributed to a teammate."
            )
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
                key_type=_validate_api_key_type(key_type),
                created_by_user_id=created_by_user_id,
                created_for_user_id=created_for_user_id,
                attributed_to_user_id=attributed_to_user_id,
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


async def _lock_trial_email_key(session: AsyncSession, key: str | None) -> None:
    """Serialize concurrent grant checks for alias accounts of one inbox.

    Two alias accounts bootstrapping in parallel would each pass the alias
    dedup read before either commits. Row locks can't cover the alias set
    without deadlocking against each transaction's own upsert row lock, so a
    transaction-scoped advisory lock on the canonical key serializes them.
    SQLite (tests) is single-writer and needs no lock.
    """
    if key is None:
        return
    if session.get_bind().dialect.name != "postgresql":
        return
    await session.execute(select(func.pg_advisory_xact_lock(func.hashtext(key))))


def _is_trial_credit_eligible(*, email: str, email_verified: bool) -> bool:
    if not email_verified:
        return False
    return _trial_email_key(email) is not None


# Gmail treats googlemail.com as gmail.com and delivers all dot/plus alias
# variants of a local part to the same inbox, so those variants must share one
# canonical key or a single inbox could farm a grant per alias.
_TRIAL_EMAIL_DOMAIN_ALIASES = {"googlemail.com": "gmail.com"}


def _trial_email_key(email: str) -> str | None:
    """Canonical inbox key for trial-credit dedup, or None when ineligible."""
    local, sep, domain = email.lower().partition("@")
    if not sep:
        return None
    domain = _TRIAL_EMAIL_DOMAIN_ALIASES.get(domain, domain)
    if domain not in TRIAL_CREDIT_ELIGIBLE_EMAIL_DOMAINS:
        return None
    local = local.split("+", 1)[0].replace(".", "")
    if not local:
        return None
    return f"{local}@{domain}"


def _validate_creatable_api_key_type(key_type: str) -> str:
    return _validate_api_key_type(key_type)


def _validate_api_key_type(key_type: str) -> str:
    normalized = key_type.strip().lower()
    if normalized not in SUPPORTED_API_KEY_TYPES:
        raise ValueError(f"Unsupported API key type {key_type!r}.")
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


async def _require_membership(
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
    if membership is not None:
        return organization, membership
    if await _is_platform_admin_user(session, user_id=user_id):
        return organization, _build_platform_admin_membership(
            organization_id=organization_id,
            user_id=user_id,
        )
    raise OrganizationAccessError(
        f"User {user_id!r} cannot access organization {organization_id!r}."
    )


async def _require_admin_membership(
    session: AsyncSession,
    *,
    organization_id: str,
    user_id: str,
    include_deleted: bool = False,
) -> tuple[Organization, OrganizationMembership]:
    organization, membership = await _require_membership(
        session,
        organization_id=organization_id,
        user_id=user_id,
        include_deleted=include_deleted,
    )
    if membership.role not in {OrganizationRole.OWNER, OrganizationRole.ADMIN}:
        raise OrganizationPermissionError(
            f"User {user_id!r} cannot manage organization {organization_id!r}."
        )
    return organization, membership
