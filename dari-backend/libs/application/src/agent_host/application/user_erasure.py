"""Platform admin erasure of one user's personal data (GDPR Article 17)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.db import (
    LinkGrant,
    LinkToken,
    LinkUsage,
    ModelRouter,
    Organization,
    OrganizationApiKey,
    OrganizationCredential,
    OrganizationInvitation,
    OrganizationMembership,
    RoutingPrefixEntry,
    RoutingRequest,
    User,
)
from agent_host.domain import OrganizationRole
from agent_host.execution import ObjectStore

BLOB_DELETE_CONCURRENCY = 32
ERASED_EMAIL_DOMAIN = "erased.invalid"
ERASED_KEY_LABEL = "Erased Key"


@dataclass(frozen=True, slots=True)
class UserErasureResult:
    user_id: str
    erased_organization_ids: list[str]
    left_organization_ids: list[str]
    credentials_wiped: int
    api_keys_revoked: int
    routing_requests_deleted: int
    blobs_deleted: int


class UserErasureService:
    """Erase a user and every organization that belongs only to them.

    Organizations the user shares with others keep their data; the user just
    leaves them. Billing records (cost events, credit grants, subscriptions)
    are kept because they carry no content and must be retained by law; they
    point at an anonymized user and a soft-deleted organization.
    """

    def __init__(self, *, object_store: ObjectStore) -> None:
        self._object_store = object_store

    async def erase_user(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        confirm_email: str,
    ) -> UserErasureResult:
        user = await session.get(User, user_id)
        if user is None:
            raise LookupError(f"Unknown user {user_id!r}.")
        # Phone-only users confirm with their phone number.
        identity = user.email or user.phone or ""
        if confirm_email.strip().lower() != identity.lower():
            raise ValueError("Confirmation email does not match the user.")

        memberships = list(
            await session.scalars(
                select(OrganizationMembership).where(
                    OrganizationMembership.user_id == user.id
                )
            )
        )
        member_counts = dict(
            (
                await session.execute(
                    select(
                        OrganizationMembership.organization_id,
                        func.count(),
                    )
                    .where(
                        OrganizationMembership.organization_id.in_(
                            [m.organization_id for m in memberships]
                        )
                    )
                    .group_by(OrganizationMembership.organization_id)
                )
            ).all()
        )
        personal_org_ids = set(
            await session.scalars(
                select(Organization.id).where(
                    Organization.personal_owner_user_id == user.id
                )
            )
        )
        erased_org_ids = sorted(
            personal_org_ids
            | {
                m.organization_id
                for m in memberships
                if member_counts.get(m.organization_id, 0) <= 1
            }
        )
        shared_memberships = [
            m for m in memberships if m.organization_id not in erased_org_ids
        ]
        for membership in shared_memberships:
            if membership.role == OrganizationRole.OWNER:
                await self._require_other_owner(session, membership)

        # Content blobs go first: if this request dies partway, the user row is
        # untouched and the admin can rerun with the same confirmation email.
        blob_targets = [
            (bucket, key)
            for bucket, *keys in (
                await session.execute(
                    select(
                        RoutingRequest.blob_bucket,
                        RoutingRequest.request_blob_key,
                        RoutingRequest.response_blob_key,
                        RoutingRequest.selector_prompt_blob_key,
                        RoutingRequest.selector_output_blob_key,
                    ).where(RoutingRequest.organization_id.in_(erased_org_ids))
                )
            ).all()
            if bucket is not None
            for key in keys
            if key is not None
        ]
        await self._delete_blobs(blob_targets)

        now = datetime.now(tz=UTC)
        router_ids = select(ModelRouter.id).where(
            ModelRouter.organization_id.in_(erased_org_ids)
        )
        await session.execute(
            delete(RoutingPrefixEntry).where(RoutingPrefixEntry.router_id.in_(router_ids))
        )
        routing_requests_deleted = (
            await session.execute(
                delete(RoutingRequest).where(
                    RoutingRequest.organization_id.in_(erased_org_ids)
                )
            )
        ).rowcount
        # Rows stay because router bindings reference them; the secret does not.
        credentials_wiped = (
            await session.execute(
                update(OrganizationCredential)
                .where(
                    (OrganizationCredential.owner_user_id == user.id)
                    | OrganizationCredential.organization_id.in_(erased_org_ids)
                )
                .values(
                    ciphertext="",
                    value_fingerprint="",
                    safe_metadata={},
                    label=None,
                    deleted_at=func.coalesce(OrganizationCredential.deleted_at, now),
                    updated_at=now,
                )
            )
        ).rowcount
        # Labels and device names often hold the person's name or hostname, so
        # they are dropped along with the revocation.
        personal_key_filter = (OrganizationApiKey.created_for_user_id == user.id) | (
            OrganizationApiKey.organization_id.in_(erased_org_ids)
        )
        api_keys_revoked = (
            await session.execute(
                update(OrganizationApiKey)
                .where(OrganizationApiKey.revoked_at.is_(None), personal_key_filter)
                .values(revoked_at=now, label=ERASED_KEY_LABEL, device_name=None)
            )
        ).rowcount
        await session.execute(
            update(OrganizationApiKey)
            .where(personal_key_filter)
            .values(label=ERASED_KEY_LABEL, device_name=None)
        )
        # Apps the person linked lose access with their keys, and the usage
        # their requests left for those apps to read goes too.
        user_grants = select(LinkGrant.id).where(LinkGrant.user_id == user.id)
        await session.execute(
            delete(LinkToken).where(LinkToken.grant_id.in_(user_grants))
        )
        await session.execute(
            delete(LinkUsage).where(LinkUsage.grant_id.in_(user_grants))
        )
        await session.execute(
            update(LinkGrant)
            .where(LinkGrant.user_id == user.id, LinkGrant.revoked_at.is_(None))
            .values(revoked_at=now, revoked_by="user", code_hash=None)
        )
        # Attribution must reference a current membership, so clear it before
        # the shared memberships below are deleted.
        await session.execute(
            update(OrganizationApiKey)
            .where(OrganizationApiKey.attributed_to_user_id == user.id)
            .values(attributed_to_user_id=None)
        )
        # Invitations to erased orgs go regardless of recipient; invitations to
        # this person's email go from any org they were invited to.
        await session.execute(
            delete(OrganizationInvitation).where(
                OrganizationInvitation.organization_id.in_(erased_org_ids)
                | (
                    func.lower(OrganizationInvitation.email)
                    == (user.email or "").lower()
                )
            )
        )
        for membership in shared_memberships:
            await session.delete(membership)
        for organization in await session.scalars(
            select(Organization).where(Organization.id.in_(erased_org_ids))
        ):
            organization.name = "Erased Organization"
            organization.slug = f"erased-{organization.id}"
            organization.deleted_at = organization.deleted_at or now
        # The row stays because billing and audit rows reference it; nothing in
        # it identifies the person, and their next sign-in creates a new user.
        user.email = f"{user.id}@{ERASED_EMAIL_DOMAIN}"
        user.phone = None
        user.display_name = None
        user.supabase_user_id = f"erased:{user.id}"
        await session.commit()

        return UserErasureResult(
            user_id=user.id,
            erased_organization_ids=erased_org_ids,
            left_organization_ids=sorted(m.organization_id for m in shared_memberships),
            credentials_wiped=credentials_wiped,
            api_keys_revoked=api_keys_revoked,
            routing_requests_deleted=routing_requests_deleted,
            blobs_deleted=len(blob_targets),
        )

    async def _require_other_owner(
        self, session: AsyncSession, membership: OrganizationMembership
    ) -> None:
        other_owner = await session.scalar(
            select(OrganizationMembership.user_id).where(
                OrganizationMembership.organization_id == membership.organization_id,
                OrganizationMembership.role == OrganizationRole.OWNER,
                OrganizationMembership.user_id != membership.user_id,
            )
        )
        if other_owner is None:
            raise ValueError(
                f"User is the only owner of shared organization "
                f"{membership.organization_id!r}; transfer ownership first."
            )

    async def _delete_blobs(self, targets: list[tuple[str, str]]) -> None:
        semaphore = asyncio.Semaphore(BLOB_DELETE_CONCURRENCY)

        async def delete_one(bucket: str, object_key: str) -> None:
            async with semaphore:
                await self._object_store.delete_object(
                    bucket=bucket, object_key=object_key
                )

        await asyncio.gather(*(delete_one(bucket, key) for bucket, key in targets))
