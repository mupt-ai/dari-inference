"""Platform router-template publishing and organization discovery."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import (
    ROUTER_PRIMARY_RETRIES_DEFAULT,
    ROUTER_TEMPLATE_DESCRIPTION_MAX_CHARS,
    RouterTemplateStoredConfigBody,
)
from agent_host.contracts.helpers.strings import (
    normalize_optional_string,
    normalize_required_string,
)
from agent_host.db import RouterTemplate
from agent_host.domain import generate_prefixed_id

from .errors import RouterTemplateNotFoundError
from .organizations import _require_admin_membership
from .routing import normalize_router_template_configuration


@dataclass(frozen=True, slots=True)
class RouterTemplateSummary:
    id: str
    name: str
    description: str | None
    config: RouterTemplateStoredConfigBody
    created_by_user_id: str
    created_at: datetime
    updated_at: datetime
    published_at: datetime | None


class RouterTemplateService:
    async def list_admin_templates(
        self,
        session: AsyncSession,
    ) -> list[RouterTemplateSummary]:
        result = await session.execute(
            select(RouterTemplate).order_by(
                RouterTemplate.updated_at.desc(),
                RouterTemplate.id.asc(),
            )
        )
        return [self._summary(record) for record in result.scalars()]

    async def list_published_templates(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
    ) -> list[RouterTemplateSummary]:
        await _require_admin_membership(
            session,
            organization_id=organization_id,
            user_id=user_id,
        )
        result = await session.execute(
            select(RouterTemplate)
            .where(RouterTemplate.published_at.is_not(None))
            .order_by(
                RouterTemplate.published_at.desc(),
                RouterTemplate.id.asc(),
            )
        )
        return [self._summary(record) for record in result.scalars()]

    async def get_admin_template(
        self,
        session: AsyncSession,
        template_id: str,
    ) -> RouterTemplateSummary:
        return self._summary(await self._get(session, template_id))

    async def create_template(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        name: str,
        description: str | None,
        enabled_models: list[str],
        eval_ids: list[str] | None = None,
        model_providers: dict[str, str] | None = None,
        routing_strategy: str | None = None,
        custom_config: dict[str, object] | None = None,
        model_thinking_levels: dict[str, list[str]] | None = None,
        fast_models: list[str] | None = None,
        speculative_routing: bool = True,
        primary_retries: int = ROUTER_PRIMARY_RETRIES_DEFAULT,
        model_fallback_enabled: bool = True,
        fallback_requires_different_provider: bool = True,
        personal_oauth_enabled: bool = True,
        personal_oauth_fallback_enabled: bool = True,
        eval_score_imputation: bool = False,
    ) -> RouterTemplateSummary:
        config = await normalize_router_template_configuration(
            session,
            enabled_models=enabled_models,
            eval_ids=eval_ids,
            model_providers=model_providers,
            routing_strategy=routing_strategy,
            custom_config=custom_config,
            model_thinking_levels=model_thinking_levels,
            fast_models=fast_models,
            speculative_routing=speculative_routing,
            primary_retries=primary_retries,
            model_fallback_enabled=model_fallback_enabled,
            fallback_requires_different_provider=fallback_requires_different_provider,
            personal_oauth_enabled=personal_oauth_enabled,
            personal_oauth_fallback_enabled=personal_oauth_fallback_enabled,
            eval_score_imputation=eval_score_imputation,
        )
        now = datetime.now(tz=UTC)
        record = RouterTemplate(
            id=generate_prefixed_id("rtpl"),
            name=self._normalize_name(name),
            description=self._normalize_description(description),
            config_json=config.model_dump(mode="json"),
            created_by_user_id=user_id,
            created_at=now,
            updated_at=now,
            published_at=None,
        )
        session.add(record)
        await session.commit()
        return self._summary(record)

    async def update_template(
        self,
        session: AsyncSession,
        template_id: str,
        *,
        name: str,
        description: str | None,
        enabled_models: list[str],
        eval_ids: list[str] | None = None,
        model_providers: dict[str, str] | None = None,
        routing_strategy: str | None = None,
        custom_config: dict[str, object] | None = None,
        model_thinking_levels: dict[str, list[str]] | None = None,
        fast_models: list[str] | None = None,
        speculative_routing: bool = True,
        primary_retries: int = ROUTER_PRIMARY_RETRIES_DEFAULT,
        model_fallback_enabled: bool = True,
        fallback_requires_different_provider: bool = True,
        personal_oauth_enabled: bool = True,
        personal_oauth_fallback_enabled: bool = True,
        eval_score_imputation: bool = False,
    ) -> RouterTemplateSummary:
        record = await self._get(session, template_id)
        config = await normalize_router_template_configuration(
            session,
            enabled_models=enabled_models,
            eval_ids=eval_ids,
            model_providers=model_providers,
            routing_strategy=routing_strategy,
            custom_config=custom_config,
            model_thinking_levels=model_thinking_levels,
            fast_models=fast_models,
            speculative_routing=speculative_routing,
            primary_retries=primary_retries,
            model_fallback_enabled=model_fallback_enabled,
            fallback_requires_different_provider=fallback_requires_different_provider,
            personal_oauth_enabled=personal_oauth_enabled,
            personal_oauth_fallback_enabled=personal_oauth_fallback_enabled,
            eval_score_imputation=eval_score_imputation,
        )
        record.name = self._normalize_name(name)
        record.description = self._normalize_description(description)
        record.config_json = config.model_dump(mode="json")
        record.updated_at = datetime.now(tz=UTC)
        await session.commit()
        return self._summary(record)

    async def publish_template(
        self,
        session: AsyncSession,
        template_id: str,
    ) -> RouterTemplateSummary:
        record = await self._get(session, template_id)
        config = self._stored_config(record)
        normalized = await normalize_router_template_configuration(
            session,
            enabled_models=config.enabled_models,
            eval_ids=config.eval_ids,
            model_providers=config.model_providers,
            routing_strategy=config.routing_strategy,
            custom_config=(
                config.custom_config.model_dump()
                if config.custom_config is not None
                else None
            ),
            model_thinking_levels=config.model_thinking_levels,
            fast_models=config.fast_models,
            speculative_routing=config.speculative_routing,
            primary_retries=config.primary_retries,
            model_fallback_enabled=config.model_fallback_enabled,
            fallback_requires_different_provider=(
                config.fallback_requires_different_provider
            ),
            personal_oauth_enabled=config.personal_oauth_enabled,
            personal_oauth_fallback_enabled=config.personal_oauth_fallback_enabled,
            eval_score_imputation=config.eval_score_imputation,
        )
        now = datetime.now(tz=UTC)
        record.config_json = normalized.model_dump(mode="json")
        record.published_at = now
        record.updated_at = now
        await session.commit()
        return self._summary(record)

    async def unpublish_template(
        self,
        session: AsyncSession,
        template_id: str,
    ) -> RouterTemplateSummary:
        record = await self._get(session, template_id)
        record.published_at = None
        record.updated_at = datetime.now(tz=UTC)
        await session.commit()
        return self._summary(record)

    async def _get(
        self,
        session: AsyncSession,
        template_id: str,
    ) -> RouterTemplate:
        record = await session.get(RouterTemplate, template_id)
        if record is None:
            raise RouterTemplateNotFoundError(
                f"Unknown router template {template_id!r}."
            )
        return record

    def _summary(self, record: RouterTemplate) -> RouterTemplateSummary:
        return RouterTemplateSummary(
            id=record.id,
            name=record.name,
            description=record.description,
            config=self._stored_config(record),
            created_by_user_id=record.created_by_user_id,
            created_at=record.created_at,
            updated_at=record.updated_at,
            published_at=record.published_at,
        )

    @staticmethod
    def _stored_config(record: RouterTemplate) -> RouterTemplateStoredConfigBody:
        return RouterTemplateStoredConfigBody.model_validate(record.config_json)

    @staticmethod
    def _normalize_name(value: str) -> str:
        return normalize_required_string(
            value, label="Router template name", max_chars=120
        )

    @staticmethod
    def _normalize_description(value: str | None) -> str | None:
        return normalize_optional_string(
            value,
            label="Router template description",
            max_chars=ROUTER_TEMPLATE_DESCRIPTION_MAX_CHARS,
        )
