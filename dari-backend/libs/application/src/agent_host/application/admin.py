"""Platform admin read/write operations."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.db import (
    Agent,
    CostEvent,
    Organization,
    ModelRouter,
    ModelRouterEnabledModel,
    OrganizationCreditGrant,
    OrganizationMembership,
    Session,
    User,
)
from agent_host.db import aggregate_cost_events_by_scope, summarize_active_credit_grants
from agent_host.domain import generate_prefixed_id

from agent_host.contracts.helpers.datetimes import normalize_utc

from .routing_model_catalog import provider_for_model

ADMIN_EMAILS = frozenset({"avyay@mupt.ai", "ben@mupt.ai"})


@dataclass(frozen=True, slots=True)
class AdminUserSummary:
    user_id: str
    email: str
    display_name: str | None
    created_at: datetime
    session_count: int
    total_cost_usd: Decimal


@dataclass(frozen=True, slots=True)
class AdminOrganizationSummary:
    id: str
    name: str
    slug: str
    created_by_user_id: str
    created_by_email: str
    created_at: datetime
    deleted_at: datetime | None
    credit_granted_usd: Decimal
    credit_used_usd: Decimal
    credit_remaining_usd: Decimal
    outstanding_message_limit: int
    agent_count: int
    session_count: int


@dataclass(frozen=True, slots=True)
class AdminAgentSummary:
    id: str
    name: str
    organization_id: str
    organization_name: str
    created_at: datetime
    deleted_at: datetime | None
    total_cost_usd: Decimal
    session_count: int


@dataclass(frozen=True, slots=True)
class AdminRouterSummary:
    id: str
    name: str
    organization_id: str
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None
    enabled_models: tuple[str, ...]
    providers: tuple[str, ...]
    routing_strategy: str
    zdr: bool


@dataclass(frozen=True, slots=True)
class AdminOrganizationDetail:
    organization: AdminOrganizationSummary
    users: list[AdminUserSummary]
    agents: list[AdminAgentSummary]
    routers: list[AdminRouterSummary]


@dataclass(frozen=True, slots=True)
class AdminCreditGrant:
    id: str
    organization_id: str
    amount_usd: Decimal
    note: str | None
    expires_at: datetime | None
    created_at: datetime
    created_by_user_id: str


class AdminService:
    """Operations reserved for hard-coded platform admins."""

    def is_admin_email(self, email: str) -> bool:
        return email.strip().lower() in ADMIN_EMAILS

    async def require_admin_user_id(
        self,
        session: AsyncSession,
        *,
        supabase_user_id: str,
        email: str,
    ) -> str:
        """Resolve and authorize a hard-coded platform admin."""
        if not self.is_admin_email(email):
            raise PermissionError("Platform admin access is required.")
        result = await session.execute(
            select(User.id).where(User.supabase_user_id == supabase_user_id)
        )
        user_id = result.scalar_one_or_none()
        if user_id is None:
            raise PermissionError(
                "User has not been bootstrapped yet. Call POST /v1/me/bootstrap first."
            )
        return user_id

    async def search_organizations(
        self,
        session: AsyncSession,
        *,
        query: str,
        limit: int = 20,
        include_deleted: bool = False,
    ) -> list[AdminOrganizationSummary]:
        """Search organizations without loading the whole platform."""
        normalized = query.strip()
        if not normalized:
            return []
        pattern = f"%{normalized}%"
        safe_limit = max(1, min(limit, 50))
        search_filter = or_(
            Organization.id.ilike(pattern),
            Organization.name.ilike(pattern),
            Organization.slug.ilike(pattern),
            User.email.ilike(pattern),
        )
        if not include_deleted:
            search_filter = and_(Organization.deleted_at.is_(None), search_filter)
        return await self._list_organizations(
            session,
            filters=search_filter,
            limit=safe_limit,
        )

    async def get_organization_detail(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
    ) -> AdminOrganizationDetail:
        """Return admin data scoped to one organization."""
        organizations = await self._list_organizations(
            session,
            filters=(Organization.id == organization_id),
            limit=1,
        )
        if not organizations:
            raise LookupError(f"Unknown organization {organization_id!r}.")
        return AdminOrganizationDetail(
            organization=organizations[0],
            users=await self._list_users_for_organization(
                session, organization_id=organization_id
            ),
            agents=await self._list_agents(session, organization_id=organization_id),
            routers=await self._list_routers(session, organization_id=organization_id),
        )

    async def update_organization_limits(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
        outstanding_message_limit: int,
    ) -> AdminOrganizationSummary:
        """Update admin-managed limits for one organization."""
        if outstanding_message_limit < 1:
            raise ValueError("outstanding_message_limit must be positive.")
        organization = await session.get(Organization, organization_id)
        if organization is None or organization.deleted_at is not None:
            raise LookupError(f"Unknown organization {organization_id!r}.")
        organization.outstanding_message_limit = outstanding_message_limit
        await session.commit()
        organizations = await self._list_organizations(
            session,
            filters=(Organization.id == organization_id),
            limit=1,
        )
        if not organizations:
            raise LookupError(f"Unknown organization {organization_id!r}.")
        return organizations[0]

    async def update_router_retention(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
        router_id: str,
        zdr: bool,
    ) -> AdminRouterSummary:
        """Update admin-managed retention for one router."""
        organization = await session.get(Organization, organization_id)
        if organization is None or organization.deleted_at is not None:
            raise LookupError(f"Unknown organization {organization_id!r}.")
        result = await session.scalars(
            select(ModelRouter).where(
                ModelRouter.id == router_id,
                ModelRouter.organization_id == organization_id,
                ModelRouter.deleted_at.is_(None),
            )
        )
        router = result.one_or_none()
        if router is None:
            raise LookupError(f"Unknown router {router_id!r}.")
        router.zdr = zdr
        router.updated_at = datetime.now(tz=UTC)
        await session.commit()
        model_ids_by_router = await self._router_model_ids(
            session, router_ids=[router.id]
        )
        return _admin_router_summary(
            router, model_ids=model_ids_by_router.get(router.id, ())
        )

    async def grant_credits(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
        amount_usd: Decimal,
        note: str | None,
        expires_at: datetime | None,
        created_by_user_id: str,
    ) -> AdminCreditGrant:
        """Create one admin credit grant for an organization."""
        organization = await session.get(Organization, organization_id)
        if organization is None:
            raise LookupError(f"Unknown organization {organization_id!r}.")
        if organization.deleted_at is not None:
            raise LookupError(f"Unknown organization {organization_id!r}.")
        grant = OrganizationCreditGrant(
            id=generate_prefixed_id("ocg"),
            organization_id=organization_id,
            amount_usd=amount_usd,
            grant_kind="admin",
            source_type="admin",
            source_id=created_by_user_id,
            note=note.strip() if note and note.strip() else None,
            created_by_user_id=created_by_user_id,
            expires_at=expires_at,
        )
        session.add(grant)
        await session.commit()
        return AdminCreditGrant(
            id=grant.id,
            organization_id=grant.organization_id,
            amount_usd=Decimal(grant.amount_usd),
            note=grant.note,
            expires_at=normalize_utc(grant.expires_at) if grant.expires_at else None,
            created_at=normalize_utc(grant.created_at),
            created_by_user_id=grant.created_by_user_id or created_by_user_id,
        )

    async def _list_organizations(
        self,
        session: AsyncSession,
        *,
        filters=None,
        limit: int | None = None,
    ) -> list[AdminOrganizationSummary]:
        now = datetime.now(tz=UTC)
        stmt = (
            select(
                Organization,
                User.email,
                func.count(func.distinct(Agent.id)),
                func.count(func.distinct(Session.id)),
            )
            .join(User, User.id == Organization.created_by_user_id)
            .outerjoin(Agent, Agent.organization_id == Organization.id)
            .outerjoin(Session, Session.agent_id == Agent.id)
            .group_by(Organization.id, User.email)
            .order_by(Organization.created_at.desc(), Organization.id.desc())
        )
        if filters is not None:
            stmt = stmt.where(filters)
        if limit is not None:
            stmt = stmt.limit(limit)
        result = await session.execute(stmt)
        summaries: list[AdminOrganizationSummary] = []
        for organization, email, agent_count, session_count in result.all():
            credit_grants = await summarize_active_credit_grants(
                session,
                organization_id=organization.id,
                now=now,
            )
            cost_rows = await aggregate_cost_events_by_scope(
                session,
                scope="organization",
                scope_id=organization.id,
                managed=True,
            )
            credit_granted = credit_grants.total_granted_usd
            credit_used = sum((row.total_cost_usd for row in cost_rows), Decimal("0"))
            summaries.append(
                AdminOrganizationSummary(
                    id=organization.id,
                    name=organization.name,
                    slug=organization.slug,
                    created_by_user_id=organization.created_by_user_id,
                    created_by_email=email,
                    created_at=normalize_utc(organization.created_at),
                    deleted_at=(
                        normalize_utc(organization.deleted_at)
                        if organization.deleted_at
                        else None
                    ),
                    credit_granted_usd=credit_granted,
                    credit_used_usd=credit_used,
                    credit_remaining_usd=max(
                        credit_granted - credit_used, Decimal("0")
                    ),
                    outstanding_message_limit=organization.outstanding_message_limit,
                    agent_count=int(agent_count),
                    session_count=int(session_count),
                )
            )
        return summaries

    async def _list_users_for_organization(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
    ) -> list[AdminUserSummary]:
        result = await session.execute(
            select(
                User,
                func.count(func.distinct(Session.id)),
                func.coalesce(func.sum(CostEvent.total_cost_usd), 0),
            )
            .join(OrganizationMembership, OrganizationMembership.user_id == User.id)
            .outerjoin(
                Session,
                (Session.organization_id == OrganizationMembership.organization_id)
                & (Session.created_by_user_id == User.id),
            )
            .outerjoin(CostEvent, CostEvent.session_id == Session.id)
            .where(OrganizationMembership.organization_id == organization_id)
            .group_by(User.id)
            .order_by(User.created_at.desc(), User.id.desc())
        )
        return [
            AdminUserSummary(
                user_id=user.id,
                email=user.email,
                display_name=user.display_name,
                created_at=normalize_utc(user.created_at),
                session_count=int(session_count),
                total_cost_usd=Decimal(total_cost),
            )
            for user, session_count, total_cost in result.all()
        ]

    async def _list_agents(
        self,
        session: AsyncSession,
        *,
        organization_id: str | None = None,
    ) -> list[AdminAgentSummary]:
        session_counts = (
            select(
                Session.agent_id.label("agent_id"),
                func.count(func.distinct(Session.id)).label("session_count"),
            )
            .group_by(Session.agent_id)
            .subquery()
        )
        cost_totals = (
            select(
                CostEvent.agent_id.label("agent_id"),
                func.coalesce(func.sum(CostEvent.total_cost_usd), 0).label(
                    "total_cost_usd"
                ),
            )
            .group_by(CostEvent.agent_id)
            .subquery()
        )
        stmt = (
            select(
                Agent,
                Organization.name,
                func.coalesce(session_counts.c.session_count, 0),
                func.coalesce(cost_totals.c.total_cost_usd, 0),
            )
            .join(Organization, Organization.id == Agent.organization_id)
            .outerjoin(session_counts, session_counts.c.agent_id == Agent.id)
            .outerjoin(cost_totals, cost_totals.c.agent_id == Agent.id)
            .order_by(Agent.created_at.desc(), Agent.id.desc())
        )
        if organization_id is not None:
            stmt = stmt.where(Agent.organization_id == organization_id)
        result = await session.execute(stmt)
        return [
            AdminAgentSummary(
                id=agent.id,
                name=agent.name,
                organization_id=agent.organization_id,
                organization_name=organization_name,
                created_at=normalize_utc(agent.created_at),
                deleted_at=normalize_utc(agent.deleted_at)
                if agent.deleted_at
                else None,
                total_cost_usd=Decimal(total_cost),
                session_count=int(session_count),
            )
            for agent, organization_name, session_count, total_cost in result.all()
        ]

    async def _list_routers(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
    ) -> list[AdminRouterSummary]:
        result = await session.scalars(
            select(ModelRouter)
            .where(ModelRouter.organization_id == organization_id)
            .order_by(ModelRouter.created_at.desc(), ModelRouter.id.desc())
        )
        routers = list(result)
        model_ids_by_router = await self._router_model_ids(
            session, router_ids=[router.id for router in routers]
        )
        return [
            _admin_router_summary(
                router, model_ids=model_ids_by_router.get(router.id, ())
            )
            for router in routers
        ]

    async def _router_model_ids(
        self, session: AsyncSession, *, router_ids: list[str]
    ) -> dict[str, tuple[str, ...]]:
        if not router_ids:
            return {}
        result = await session.execute(
            select(
                ModelRouterEnabledModel.router_id,
                ModelRouterEnabledModel.model_id,
            )
            .where(ModelRouterEnabledModel.router_id.in_(router_ids))
            .order_by(
                ModelRouterEnabledModel.router_id.asc(),
                ModelRouterEnabledModel.row_index.asc(),
                ModelRouterEnabledModel.model_id.asc(),
            )
        )
        grouped: dict[str, list[str]] = {router_id: [] for router_id in router_ids}
        for router_id, model_id in result.all():
            grouped.setdefault(router_id, []).append(model_id)
        return {router_id: tuple(model_ids) for router_id, model_ids in grouped.items()}


def _admin_router_summary(
    router: ModelRouter, *, model_ids: tuple[str, ...]
) -> AdminRouterSummary:
    return AdminRouterSummary(
        id=router.id,
        name=router.name,
        organization_id=router.organization_id,
        created_at=normalize_utc(router.created_at),
        updated_at=normalize_utc(router.updated_at),
        deleted_at=normalize_utc(router.deleted_at) if router.deleted_at else None,
        enabled_models=model_ids,
        providers=tuple(
            sorted({provider_for_model(model_id) for model_id in model_ids})
        ),
        routing_strategy=router.routing_strategy,
        zdr=router.zdr,
    )
