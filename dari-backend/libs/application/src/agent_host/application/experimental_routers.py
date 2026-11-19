"""Router templates anyone publishes for `dari <agent> --template <name>`."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts.helpers.datetimes import normalize_utc
from agent_host.contracts.router_spec_api import RouterSpecBody
from agent_host.db import ExperimentalRouter, ModelRouter

from .organizations import _require_admin_membership
from .router_specs import RouterSpecService, spec_from_router, spec_with_payment
from .routing import ModelRouterService, ModelRouterSummary
from .routing_model_catalog import router_model_ids

_FLAG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
# Client key of the router an experiment sets up in a caller's organization.
CLIENT_KEY_PREFIX = "dari-experiment:"


@dataclass(frozen=True, slots=True)
class ExperimentalRouterSummary:
    flag: str
    name: str
    description: str | None
    allow_byok: bool
    allow_managed: bool
    source_router_id: str
    # The organization whose router it publishes; only it changes the flag.
    organization_id: str
    published_by_user_id: str
    created_at: datetime
    updated_at: datetime


class ExperimentalRouterService:
    def __init__(self, *, router_service: ModelRouterService) -> None:
        self._router_service = router_service

    async def list_experimental_routers(
        self, session: AsyncSession
    ) -> list[ExperimentalRouterSummary]:
        # A deleted source router leaves nothing to apply.
        result = await session.execute(
            select(ExperimentalRouter, ModelRouter.organization_id)
            .join(ModelRouter, ModelRouter.id == ExperimentalRouter.source_router_id)
            .where(ModelRouter.deleted_at.is_(None))
            .order_by(ExperimentalRouter.flag)
        )
        return [_summary(record, org) for record, org in result.tuples()]

    async def publish(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        source_router_id: str,
        flag: str | None = None,
        name: str | None = None,
        description: str | None = None,
        allow_byok: bool = True,
        allow_managed: bool = True,
        user_id: str,
    ) -> ExperimentalRouterSummary:
        """Publish one of the organization's routers under a flag, or replace
        what the organization's flag publishes. The flag and name
        default to the router's own."""
        await _require_admin_membership(
            session, organization_id=organization_id, user_id=user_id
        )
        router = await session.get(ModelRouter, source_router_id)
        if (
            router is None
            or router.organization_id != organization_id
            or router.deleted_at is not None
        ):
            raise LookupError(f"Unknown router {source_router_id!r}.")
        if (router.client_key or "").startswith(CLIENT_KEY_PREFIX):
            raise ValueError("Publish your own router, not a copy of another flag's.")
        source = await self._router_service.active_router_summary(
            session, source_router_id
        )
        name = (name or "").strip() or source.name
        flag = (flag or "").strip().lower().removeprefix("--") or _slug(source.name)
        if not _FLAG_PATTERN.fullmatch(flag):
            raise ValueError(
                "Template name must be lowercase letters, digits, and dashes, such as deepseek-subagent."
            )
        # Every organization copies the router, so it may use only models
        # every organization has.
        shared_models = await router_model_ids(session)
        private = [
            model for model in source.enabled_models if model not in shared_models
        ]
        if private:
            raise ValueError(
                f"Router uses custom models other organizations do not have: {', '.join(private)}."
            )
        now = datetime.now(tz=UTC)
        record = await session.get(ExperimentalRouter, flag)
        if record is None:
            record = ExperimentalRouter(flag=flag, created_at=now)
            session.add(record)
        elif await self._owner(session, record) not in (organization_id, None):
            raise ValueError(f"Template {flag} is taken; pick another name.")
        record.name = name
        record.description = (description or "").strip() or None
        record.allow_byok = allow_byok
        record.allow_managed = allow_managed
        record.source_router_id = source.id
        record.published_by_user_id = user_id
        record.updated_at = now
        try:
            await session.commit()
        except IntegrityError as exc:
            # Another publish took the name between the read and the commit.
            await session.rollback()
            raise ValueError(f"Template {flag} is taken; pick another name.") from exc
        return _summary(record, organization_id)

    async def unpublish(
        self,
        session: AsyncSession,
        *,
        flag: str,
        organization_id: str | None,
        user_id: str | None = None,
    ) -> None:
        """Stop publishing a flag. Only its organization does this, except a
        Dari admin taking it down, who passes no organization."""
        record = await session.get(ExperimentalRouter, flag)
        if record is None:
            raise LookupError(f"Unknown template {flag}.")
        if organization_id is not None:
            await _require_admin_membership(
                session, organization_id=organization_id, user_id=user_id or ""
            )
            if await self._owner(session, record) not in (organization_id, None):
                raise LookupError(f"Unknown template {flag}.")
        await session.delete(record)
        await session.commit()

    async def spec(self, session: AsyncSession, flag: str) -> RouterSpecBody:
        """The template as a spec, for a self-hosted gateway to run."""
        experiment = await session.get(ExperimentalRouter, flag)
        if experiment is None:
            raise LookupError(f"Unknown template {flag}.")
        source_org = await self._owner(session, experiment)
        if source_org is None:
            raise LookupError(f"Unknown template {flag}.")
        source = await self._router_service.active_router_summary(
            session, experiment.source_router_id
        )
        return spec_with_payment(
            await spec_from_router(session, source, organization_id=source_org),
            name=experiment.name,
            allow_byok=experiment.allow_byok,
            allow_managed=experiment.allow_managed,
        )

    async def apply(
        self,
        session: AsyncSession,
        organization_id: str,
        flag: str,
        *,
        user_id: str,
    ) -> ModelRouterSummary:
        """Set up the template's router in an organization, or bring the one
        it set up earlier up to date with what the publisher sets now. Each
        model gets the first source the publisher allows; the CLI's models
        picker then lets the caller change how each is paid for."""
        experiment = await session.get(ExperimentalRouter, flag)
        if experiment is None:
            raise LookupError(f"Unknown template {flag}.")
        source = await self._router_service.active_router_summary(
            session, experiment.source_router_id
        )
        source_org = await self._owner(session, experiment)
        spec = spec_with_payment(
            await spec_from_router(
                session, source, organization_id=source_org or organization_id
            ),
            name=experiment.name,
            allow_byok=experiment.allow_byok,
            allow_managed=experiment.allow_managed,
        )
        return await RouterSpecService(router_service=self._router_service).apply(
            session,
            organization_id,
            spec,
            user_id=user_id,
            client_key=CLIENT_KEY_PREFIX + flag,
        )

    async def _owner(
        self, session: AsyncSession, record: ExperimentalRouter
    ) -> str | None:
        """The organization holding a flag; none once its router is deleted,
        which frees the flag."""
        return await session.scalar(
            select(ModelRouter.organization_id).where(
                ModelRouter.id == record.source_router_id,
                ModelRouter.deleted_at.is_(None),
            )
        )


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:63]


def _summary(
    record: ExperimentalRouter, organization_id: str
) -> ExperimentalRouterSummary:
    return ExperimentalRouterSummary(
        flag=record.flag,
        name=record.name,
        description=record.description,
        allow_byok=record.allow_byok,
        allow_managed=record.allow_managed,
        source_router_id=record.source_router_id,
        organization_id=organization_id,
        published_by_user_id=record.published_by_user_id,
        created_at=normalize_utc(record.created_at),
        updated_at=normalize_utc(record.updated_at),
    )
