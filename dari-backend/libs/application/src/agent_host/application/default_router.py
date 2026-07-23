"""Materialization of the organization-scoped default model router."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import DEFAULT_ROUTER_ALIAS
from agent_host.db import (
    ModelRouter,
    ModelRouterEnabledModel,
    ModelRouterEvalImport,
    Organization,
)

from .errors import OrganizationNotFoundError


@dataclass(frozen=True, slots=True)
class DefaultRouterState:
    name: str
    enabled_models: tuple[str, ...]
    eval_ids: tuple[str, ...]
    provider_names: tuple[str, ...]
    model_thinking_levels: Mapping[str, tuple[str, ...]]
    speculative_routing: bool
    primary_retries: int
    model_fallback_enabled: bool
    fallback_requires_different_provider: bool
    personal_oauth_enabled: bool
    personal_oauth_fallback_enabled: bool


def default_model_router_id(organization_id: str) -> str:
    """Return the stable, org-owned row ID behind the public `default` alias."""
    digest = hashlib.sha256(
        f"dari:{DEFAULT_ROUTER_ALIAS}:{organization_id}".encode("utf-8")
    ).hexdigest()[:24]
    return f"rtr_{DEFAULT_ROUTER_ALIAS}_{digest}"


async def materialize_default_router(
    session: AsyncSession,
    *,
    organization_id: str,
    created_by_user_id: str | None,
    state: DefaultRouterState,
    encrypt_managed_credentials: Callable[[], Awaitable[str]],
    credentials_kms_key_name: str,
) -> ModelRouter:
    router_id = default_model_router_id(organization_id)
    router = await session.get(ModelRouter, router_id)
    if router is None:
        router = await _create_default_router(
            session,
            router_id=router_id,
            organization_id=organization_id,
            created_by_user_id=created_by_user_id,
            state=state,
            encrypt_managed_credentials=encrypt_managed_credentials,
            credentials_kms_key_name=credentials_kms_key_name,
        )
        if router is not None:
            return router
        router = await session.get(ModelRouter, router_id)
        if router is None:
            raise RuntimeError("Default router disappeared after concurrent creation.")

    current_models = await _enabled_models(session, router_id)
    current_eval_ids = await _eval_ids(session, router_id)
    if _matches(router, current_models, current_eval_ids, state):
        return router

    locked_router = await session.scalar(
        select(ModelRouter).where(ModelRouter.id == router_id).with_for_update()
    )
    if locked_router is None:
        raise RuntimeError("Default router disappeared during reconciliation.")
    current_models = await _enabled_models(session, router_id)
    current_eval_ids = await _eval_ids(session, router_id)
    if _matches(locked_router, current_models, current_eval_ids, state):
        return locked_router

    providers_changed = tuple(locked_router.provider_names) != state.provider_names
    _apply_state(locked_router, state)
    if providers_changed:
        locked_router.provider_keys_ciphertext = await encrypt_managed_credentials()
        locked_router.provider_keys_kms_key_name = credentials_kms_key_name
    if current_models != state.enabled_models:
        await _replace_enabled_models(session, router_id, state.enabled_models)
    if current_eval_ids != state.eval_ids:
        await _replace_eval_ids(
            session,
            router_id,
            state.eval_ids,
            created_at=datetime.now(tz=UTC),
        )
    await session.commit()
    return locked_router


async def _create_default_router(
    session: AsyncSession,
    *,
    router_id: str,
    organization_id: str,
    created_by_user_id: str | None,
    state: DefaultRouterState,
    encrypt_managed_credentials: Callable[[], Awaitable[str]],
    credentials_kms_key_name: str,
) -> ModelRouter | None:
    organization = await session.scalar(
        select(Organization).where(Organization.id == organization_id).with_for_update()
    )
    if organization is None:
        raise OrganizationNotFoundError(f"Unknown organization {organization_id!r}.")
    existing = await session.get(ModelRouter, router_id)
    if existing is not None:
        await session.commit()
        return None

    now = datetime.now(tz=UTC)
    router = ModelRouter(
        id=router_id,
        organization_id=organization_id,
        name=state.name,
        provider_names=list(state.provider_names),
        provider_keys_ciphertext=await encrypt_managed_credentials(),
        provider_keys_kms_key_name=credentials_kms_key_name,
        routing_strategy="slm",
        custom_config_json=None,
        model_thinking_levels=_stored_thinking_levels(state),
        speculative_routing=state.speculative_routing,
        primary_retries=state.primary_retries,
        model_fallback_enabled=state.model_fallback_enabled,
        fallback_requires_different_provider=state.fallback_requires_different_provider,
        personal_oauth_enabled=state.personal_oauth_enabled,
        personal_oauth_fallback_enabled=state.personal_oauth_fallback_enabled,
        zdr=False,
        created_by_user_id=created_by_user_id or organization.created_by_user_id,
        created_at=now,
        updated_at=now,
        deleted_at=None,
    )
    session.add(router)
    await session.flush()
    await _replace_enabled_models(session, router_id, state.enabled_models)
    await _replace_eval_ids(session, router_id, state.eval_ids, created_at=now)
    await session.commit()
    return router


def _matches(
    router: ModelRouter,
    enabled_models: tuple[str, ...],
    eval_ids: tuple[str, ...],
    state: DefaultRouterState,
) -> bool:
    return (
        router.deleted_at is None
        and router.name == state.name
        and tuple(router.provider_names) == state.provider_names
        and router.routing_strategy == "slm"
        and router.custom_config_json is None
        and router.model_thinking_levels == _stored_thinking_levels(state)
        and router.speculative_routing == state.speculative_routing
        and router.primary_retries == state.primary_retries
        and router.model_fallback_enabled == state.model_fallback_enabled
        and router.fallback_requires_different_provider
        == state.fallback_requires_different_provider
        and router.personal_oauth_enabled == state.personal_oauth_enabled
        and router.personal_oauth_fallback_enabled
        == state.personal_oauth_fallback_enabled
        and not router.zdr
        and enabled_models == state.enabled_models
        and eval_ids == state.eval_ids
    )


def _apply_state(router: ModelRouter, state: DefaultRouterState) -> None:
    router.deleted_at = None
    router.name = state.name
    router.provider_names = list(state.provider_names)
    router.routing_strategy = "slm"
    router.custom_config_json = None
    router.model_thinking_levels = _stored_thinking_levels(state)
    router.speculative_routing = state.speculative_routing
    router.primary_retries = state.primary_retries
    router.model_fallback_enabled = state.model_fallback_enabled
    router.fallback_requires_different_provider = (
        state.fallback_requires_different_provider
    )
    router.personal_oauth_enabled = state.personal_oauth_enabled
    router.personal_oauth_fallback_enabled = state.personal_oauth_fallback_enabled
    router.zdr = False
    router.updated_at = datetime.now(tz=UTC)


def _stored_thinking_levels(state: DefaultRouterState) -> dict[str, list[str]]:
    return {
        model: list(thinking_levels)
        for model, thinking_levels in state.model_thinking_levels.items()
    }


async def _enabled_models(session: AsyncSession, router_id: str) -> tuple[str, ...]:
    result = await session.execute(
        select(ModelRouterEnabledModel.model_id)
        .where(ModelRouterEnabledModel.router_id == router_id)
        .order_by(
            ModelRouterEnabledModel.row_index.asc(),
            ModelRouterEnabledModel.model_id.asc(),
        )
    )
    return tuple(result.scalars())


async def _replace_enabled_models(
    session: AsyncSession,
    router_id: str,
    model_ids: tuple[str, ...],
) -> None:
    await session.execute(
        delete(ModelRouterEnabledModel).where(
            ModelRouterEnabledModel.router_id == router_id
        )
    )
    session.add_all(
        ModelRouterEnabledModel(
            router_id=router_id,
            model_id=model_id,
            row_index=index,
            fast_mode=False,
        )
        for index, model_id in enumerate(model_ids)
    )


async def _eval_ids(session: AsyncSession, router_id: str) -> tuple[str, ...]:
    result = await session.execute(
        select(ModelRouterEvalImport.eval_id)
        .where(ModelRouterEvalImport.router_id == router_id)
        .order_by(
            ModelRouterEvalImport.row_index.asc(),
            ModelRouterEvalImport.eval_id.asc(),
        )
    )
    return tuple(result.scalars())


async def _replace_eval_ids(
    session: AsyncSession,
    router_id: str,
    eval_ids: tuple[str, ...],
    *,
    created_at: datetime,
) -> None:
    await session.execute(
        delete(ModelRouterEvalImport).where(
            ModelRouterEvalImport.router_id == router_id
        )
    )
    session.add_all(
        ModelRouterEvalImport(
            router_id=router_id,
            eval_id=eval_id,
            row_index=index,
            created_at=created_at,
        )
        for index, eval_id in enumerate(eval_ids)
    )
