"""Creation of the router every new organization starts with."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.db import (
    ModelRouter,
    ModelRouterEnabledModel,
    ModelRouterProviderCredentialBinding,
)
from agent_host.domain import generate_prefixed_id

from .routing_model_catalog import initial_router_configuration


async def create_initial_router(
    session: AsyncSession,
    *,
    organization_id: str,
    created_by_user_id: str,
) -> ModelRouter:
    config = initial_router_configuration()
    now = datetime.now(tz=UTC)
    router = ModelRouter(
        id=generate_prefixed_id("rtr"),
        organization_id=organization_id,
        name=config.name,
        is_default=True,
        provider_names=sorted(set(config.model_providers.values())),
        routing_strategy="dari",
        custom_config_json=None,
        model_thinking_levels={
            model: list(thinking_levels)
            for model, thinking_levels in config.model_thinking_levels.items()
        },
        speculative_routing=config.speculative_routing,
        primary_retries=config.primary_retries,
        model_fallback_enabled=config.model_fallback_enabled,
        fallback_requires_different_provider=(
            config.fallback_requires_different_provider
        ),
        personal_oauth_enabled=config.personal_oauth_enabled,
        personal_oauth_fallback_enabled=config.personal_oauth_fallback_enabled,
        eval_score_imputation=config.eval_score_imputation,
        zdr=False,
        created_by_user_id=created_by_user_id,
        created_at=now,
        updated_at=now,
        deleted_at=None,
    )
    session.add(router)
    await session.flush()
    session.add_all(
        ModelRouterEnabledModel(
            router_id=router.id,
            model_id=model_id,
            provider=config.model_providers[model_id],
            row_index=index,
            fast_mode=False,
        )
        for index, model_id in enumerate(config.enabled_models)
    )
    session.add_all(
        ModelRouterProviderCredentialBinding(
            router_id=router.id,
            provider=provider,
            source="managed",
            credential_id=None,
            created_at=now,
            updated_at=now,
        )
        for provider in sorted(set(config.model_providers.values()))
    )
    await session.flush()
    return router
