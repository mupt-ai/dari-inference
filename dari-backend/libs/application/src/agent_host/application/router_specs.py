"""Routers as specs: read a router as one document, and set one up from it.

A spec names no credentials. Each model's sources say how it is paid for,
within what the spec's `payment.allow` permits; a model listing "key" uses
the router's saved key, or else the organization's own.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import REASONING_EFFORT_VALUES
from agent_host.contracts.router_spec_api import (
    RouterSpecBody,
    RouterSpecHostedBody,
    RouterSpecModelBody,
    RouterSpecPaymentBody,
    RouterSpecRoleBody,
    RouterSpecRolesBody,
    RouterSpecRoutingBody,
)
from agent_host.contracts.routing_api import RouterCustomRuleBody
from agent_host.db import ModelRouter, OrganizationCredential

from . import router_sources
from .errors import RouterClientKeyConflictError
from .routing import (
    SUBSCRIPTION_OAUTH_PROVIDERS,
    ModelRouterService,
    ModelRouterSummary,
)
from .routing_model_catalog import (
    normalize_model_provider_bindings,
    provider_label,
    router_model_execution_configs,
)


class RouterPaymentRequiredError(ValueError):
    """Nothing the spec allows can pay for a provider yet: the organization
    needs a subscription or key first. Unlike a bad spec, it is the
    caller's to fix by connecting one."""


class RouterSpecService:
    def __init__(self, *, router_service: ModelRouterService) -> None:
        self._router_service = router_service

    async def spec(
        self,
        session: AsyncSession,
        organization_id: str,
        router_id: str,
        *,
        user_id: str,
    ) -> RouterSpecBody:
        router = await self._router_service.get_router(
            session, organization_id, router_id, user_id=user_id
        )
        return await spec_from_router(session, router, organization_id=organization_id)

    async def apply(
        self,
        session: AsyncSession,
        organization_id: str,
        spec: RouterSpecBody,
        *,
        user_id: str,
        router_id: str | None = None,
        client_key: str | None = None,
    ) -> ModelRouterSummary:
        """Update the router to match the spec, or create it. The router is
        the one named by id, else the one holding `client_key`, else the
        organization's only router with the spec's name."""
        if spec.agents:
            raise ValueError(
                "agents: per-agent model lists run only on a self-hosted gateway for now."
            )
        current = await self._target(
            session,
            organization_id,
            user_id=user_id,
            router_id=router_id,
            client_key=client_key,
            name=spec.name,
        )
        config = await _router_config(session, organization_id, spec, current)
        if current is not None:
            return await self._router_service.update_router(
                session, organization_id, current.id, user_id=user_id, **config
            )
        try:
            return await self._router_service.create_router(
                session,
                organization_id,
                user_id=user_id,
                client_key=client_key,
                **config,
            )
        except RouterClientKeyConflictError:
            # Another caller set it up first; bring that one up to date.
            current = await self._target(
                session,
                organization_id,
                user_id=user_id,
                router_id=None,
                client_key=client_key,
                name=spec.name,
            )
            if current is None:
                raise
            config = await _router_config(session, organization_id, spec, current)
            return await self._router_service.update_router(
                session, organization_id, current.id, user_id=user_id, **config
            )

    async def _target(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
        router_id: str | None,
        client_key: str | None,
        name: str,
    ) -> ModelRouterSummary | None:
        if router_id is not None:
            return await self._router_service.get_router(
                session, organization_id, router_id, user_id=user_id
            )
        if client_key is not None:
            existing = await session.scalar(
                select(ModelRouter.id).where(
                    ModelRouter.organization_id == organization_id,
                    ModelRouter.client_key == client_key,
                    ModelRouter.deleted_at.is_(None),
                )
            )
            if existing is None:
                return None
            return await self._router_service.get_router(
                session, organization_id, existing, user_id=user_id
            )
        named = [
            router
            for router in await self._router_service.list_routers(
                session, organization_id, user_id=user_id
            )
            if router.name == name.strip()
        ]
        if len(named) > 1:
            raise ValueError(
                f"Several routers are named {name}; pass the id of the one to update."
            )
        return named[0] if named else None


async def spec_from_router(
    session: AsyncSession, router: ModelRouterSummary, *, organization_id: str
) -> RouterSpecBody:
    """The router as a spec: only what differs from a spec's defaults, and no
    credentials."""
    models = list(router.enabled_models)
    defaults = await normalize_model_provider_bindings(
        session, models, organization_id=organization_id, model_providers=None
    )
    supported = await _supported_levels(
        session, organization_id, router.model_providers, models
    )
    rules = (
        [
            RouterCustomRuleBody.model_validate(rule.to_json())
            for rule in router.custom_config.rules
        ]
        if router.routing_strategy == "custom" and router.custom_config
        else []
    )
    return RouterSpecBody(
        name=router.name,
        reset_min_hours=router.reset_min_hours,
        models=[
            RouterSpecModelBody(
                id=model,
                thinking=_restricted_levels(
                    router.model_thinking_levels.get(model), supported[model]
                ),
                provider=(
                    router.model_providers[model]
                    if router.model_providers.get(model, defaults.get(model))
                    != defaults.get(model)
                    else None
                ),
                fast=model in router.fast_models,
                sources=list(router.model_sources[model]),
            )
            for model in models
        ],
        roles=RouterSpecRolesBody(
            main=RouterSpecRoleBody(
                model=router.role_models.main, prompt=router.role_prompts.main
            ),
            subagent=RouterSpecRoleBody(
                model=router.role_models.subagent, prompt=router.role_prompts.subagent
            ),
        ),
        routing=RouterSpecRoutingBody(
            session_pinning=router.session_pinning,
            retries=router.primary_retries,
            rules=rules,
        ),
        native_compaction=router.native_compaction,
        hosted=RouterSpecHostedBody(
            speculative_routing=router.speculative_routing,
            eval_score_imputation=router.eval_score_imputation,
            allow_long_context=router.allow_long_context,
            image_capability_filtering=router.image_capability_filtering,
            lease_context=router.lease_context_enabled,
            selector_image_input=router.selector_image_input_enabled,
            output_token_overrides=router.model_output_token_overrides,
        ),
    )


def spec_with_payment(
    spec: RouterSpecBody,
    *,
    name: str,
    allow_byok: bool,
    allow_managed: bool,
) -> RouterSpecBody:
    """A template's spec: its own name and the ways its publisher allows."""
    allow = ["subscription"]
    if allow_byok:
        allow.append("key")
    if allow_managed:
        allow.append("credits")
    return spec.model_copy(
        update={
            "name": name,
            "payment": RouterSpecPaymentBody.model_validate({"allow": allow}),
        }
    )


async def _router_config(
    session: AsyncSession,
    organization_id: str,
    spec: RouterSpecBody,
    current: ModelRouterSummary | None,
) -> dict[str, Any]:
    """The create or update arguments for a spec, with each provider bound to
    a way to pay."""
    models = [model.id for model in spec.models]
    served_by = await normalize_model_provider_bindings(
        session,
        models,
        organization_id=organization_id,
        model_providers={model.id: model.provider or "" for model in spec.models},
    )
    # payment.allow limits the sources: subscription allows plan and reset,
    # key allows key, credits allows managed.
    allowed = set()
    if "subscription" in spec.payment.allow:
        allowed |= {"plan", "reset"}
    if "key" in spec.payment.allow:
        allowed.add("key")
    if "credits" in spec.payment.allow:
        allowed.add("managed")
    configs = await router_model_execution_configs(
        session, models, organization_id=organization_id, model_providers=served_by
    )
    custom = router_sources.custom_models(configs)
    plan_models = router_sources.plan_models(
        models, configs, SUBSCRIPTION_OAUTH_PROVIDERS
    )
    model_sources: dict[str, list[str]] = {}
    for model in spec.models:
        requested = router_sources.default_sources(model.id, plan_models)
        if model.sources is not None:
            requested = router_sources.check_sources(model.sources)
        kept = []
        for source in requested:
            if source in allowed:
                kept.append(source)
        model_sources[model.id] = kept
        if requested and not kept:
            raise RouterPaymentRequiredError(
                f"Nothing {spec.name} allows can serve {model.id}."
            )
    # Each provider a model lists "key" for takes the router's saved key, or
    # else the organization's own.
    kept_keys: dict[str, str] = {}
    if current is not None:
        kept_keys = current.provider_credential_ids
    own_keys = {}
    # A custom model's key comes with its catalog entry, so only the other
    # models listing "key" need the router's.
    catalog_models = {}
    for model, sources in model_sources.items():
        if model not in custom:
            catalog_models[model] = sources
    key_providers = router_sources.key_providers(catalog_models, served_by)
    if key_providers:
        own_keys = await _own_provider_credentials(session, organization_id)
    provider_credential_ids: dict[str, object] = {}
    for provider in sorted(key_providers):
        if provider in router_sources.SUBSCRIPTION_ONLY_PROVIDERS:
            continue
        if provider in kept_keys:
            provider_credential_ids[provider] = kept_keys[provider]
        elif provider in own_keys:
            provider_credential_ids[provider] = own_keys[provider]
        else:
            label = provider_label(provider)
            raise RouterPaymentRequiredError(
                f"{spec.name} uses your own {label} key; add one first."
            )
    supported = await _supported_levels(session, organization_id, served_by, models)
    rules = [rule.model_dump() for rule in spec.routing.rules]
    return dict(
        name=spec.name,
        enabled_models=models,
        provider_keys={},
        provider_credential_ids=provider_credential_ids,
        model_providers=served_by,
        routing_strategy="custom" if rules else "dari",
        custom_config={"rules": rules} if rules else None,
        role_models={
            "main": spec.roles.main.model,
            "subagent": spec.roles.subagent.model,
        },
        role_prompts={
            "main": spec.roles.main.prompt,
            "subagent": spec.roles.subagent.prompt,
        },
        model_thinking_levels={
            model.id: list(model.thinking or supported[model.id])
            for model in spec.models
        },
        model_output_token_overrides=spec.hosted.output_token_overrides,
        fast_models=[model.id for model in spec.models if model.fast],
        speculative_routing=spec.hosted.speculative_routing,
        session_pinning=spec.routing.session_pinning,
        native_compaction=spec.native_compaction,
        primary_retries=spec.routing.retries,
        model_sources=model_sources,
        reset_min_hours=spec.reset_min_hours,
        eval_score_imputation=spec.hosted.eval_score_imputation,
        image_capability_filtering=spec.hosted.image_capability_filtering,
        allow_long_context=spec.hosted.allow_long_context,
        lease_context_enabled=spec.hosted.lease_context,
        selector_image_input_enabled=spec.hosted.selector_image_input,
    )


async def _supported_levels(
    session: AsyncSession,
    organization_id: str,
    model_providers: dict[str, str],
    models: list[str],
) -> dict[str, list[str]]:
    """Each model's thinking levels, every level for a model the catalog
    does not limit."""
    configs = await router_model_execution_configs(
        session,
        models,
        organization_id=organization_id,
        model_providers={model: model_providers.get(model, "") for model in models},
    )
    levels: dict[str, list[str]] = {}
    for model in models:
        config = configs.get(model)
        limited = config.supported_thinking_levels if config is not None else None
        levels[model] = list(
            limited if limited is not None else REASONING_EFFORT_VALUES
        )
    return levels


def _restricted_levels(
    levels: list[str] | None, supported: list[str]
) -> list[str] | None:
    """The levels when they leave some out, else none: a spec offers every
    supported level by default."""
    if not levels or set(levels) >= set(supported):
        return None
    return [level for level in supported if level in levels] or list(levels)


async def _own_provider_credentials(
    session: AsyncSession, organization_id: str
) -> dict[str, str]:
    """The organization's newest saved key for each provider."""
    rows = await session.execute(
        select(OrganizationCredential.provider, OrganizationCredential.id)
        .where(
            OrganizationCredential.organization_id == organization_id,
            OrganizationCredential.scope == "organization",
            OrganizationCredential.credential_kind == "secret",
            OrganizationCredential.provider.is_not(None),
            OrganizationCredential.deleted_at.is_(None),
        )
        .order_by(OrganizationCredential.updated_at)
    )
    return {provider: credential_id for provider, credential_id in rows}
