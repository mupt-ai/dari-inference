"""Org-scoped model router management."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
import json

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.db import ModelRouter
from agent_host.domain import generate_prefixed_id

from .credentials import CredentialCipher
from .errors import OrganizationNotFoundError
from .organizations import (
    OrganizationService,
    ROUTING_API_KEY_SCOPE,
    _require_admin_membership,
)

SUPPORTED_ROUTING_PROVIDERS = {"openai", "anthropic", "openrouter"}


@dataclass(frozen=True, slots=True)
class ModelRouterSummary:
    id: str
    name: str
    enabled_models: tuple[str, ...]
    providers: tuple[str, ...]
    created_by_user_id: str
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None


@dataclass(frozen=True, slots=True)
class ResolvedModelRouter:
    organization_id: str
    enabled_models: tuple[str, ...]
    provider_keys: dict[str, str]


class ModelRouterService:
    def __init__(
        self, *, cipher: CredentialCipher, organization_service: OrganizationService
    ) -> None:
        self._cipher = cipher
        self._organization_service = organization_service

    async def list_routers(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
    ) -> list[ModelRouterSummary]:
        await _require_admin_membership(
            session, organization_id=organization_id, user_id=user_id
        )
        result = await session.execute(
            select(ModelRouter)
            .where(
                ModelRouter.organization_id == organization_id,
                ModelRouter.deleted_at.is_(None),
            )
            .order_by(ModelRouter.created_at.desc(), ModelRouter.id.asc())
        )
        return [self._summary(record) for record in result.scalars()]

    async def get_router(
        self,
        session: AsyncSession,
        organization_id: str,
        router_id: str,
        *,
        user_id: str,
    ) -> ModelRouterSummary:
        await _require_admin_membership(
            session, organization_id=organization_id, user_id=user_id
        )
        record = await self._get_active_router(session, organization_id, router_id)
        return self._summary(record)

    async def create_router(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
        name: str,
        enabled_models: list[str],
        provider_keys: dict[str, str],
    ) -> ModelRouterSummary:
        await _require_admin_membership(
            session, organization_id=organization_id, user_id=user_id
        )
        normalized_name = _normalize_name(name)
        normalized_models = _normalize_models(enabled_models)
        normalized_provider_keys = _normalize_provider_keys(provider_keys)
        _require_keys_for_models(normalized_models, normalized_provider_keys)
        now = datetime.now(tz=UTC)
        record = ModelRouter(
            id=generate_prefixed_id("rtr"),
            organization_id=organization_id,
            name=normalized_name,
            enabled_models=list(normalized_models),
            provider_names=sorted(normalized_provider_keys),
            provider_keys_ciphertext=await self._cipher.encrypt(
                json.dumps(normalized_provider_keys)
            ),
            provider_keys_kms_key_name=self._cipher.key_name,
            created_by_user_id=user_id,
            created_at=now,
            updated_at=now,
            deleted_at=None,
        )
        session.add(record)
        await session.commit()
        return self._summary(record)

    async def update_router(
        self,
        session: AsyncSession,
        organization_id: str,
        router_id: str,
        *,
        user_id: str,
        name: str,
        enabled_models: list[str],
        provider_keys: dict[str, str],
    ) -> ModelRouterSummary:
        await _require_admin_membership(
            session, organization_id=organization_id, user_id=user_id
        )
        record = await self._get_active_router(session, organization_id, router_id)
        normalized_models = _normalize_models(enabled_models)
        current_provider_keys = await self._provider_keys(record)
        updated_provider_keys = _normalize_provider_key_updates(provider_keys)
        merged_provider_keys = {**current_provider_keys, **updated_provider_keys}
        required_providers = {provider_for_model(model) for model in normalized_models}
        normalized_provider_keys = {
            provider: key
            for provider, key in merged_provider_keys.items()
            if provider in required_providers
        }
        _require_keys_for_models(normalized_models, normalized_provider_keys)
        record.name = _normalize_name(name)
        record.enabled_models = list(normalized_models)
        record.provider_names = sorted(normalized_provider_keys)
        record.provider_keys_ciphertext = await self._cipher.encrypt(
            json.dumps(normalized_provider_keys)
        )
        record.provider_keys_kms_key_name = self._cipher.key_name
        record.updated_at = datetime.now(tz=UTC)
        await session.commit()
        return self._summary(record)

    async def delete_router(
        self,
        session: AsyncSession,
        organization_id: str,
        router_id: str,
        *,
        user_id: str,
    ) -> ModelRouterSummary:
        await _require_admin_membership(
            session, organization_id=organization_id, user_id=user_id
        )
        record = await self._get_active_router(session, organization_id, router_id)
        record.deleted_at = datetime.now(tz=UTC)
        record.updated_at = record.deleted_at
        await session.commit()
        return self._summary(record)

    async def resolve_router(
        self,
        session: AsyncSession,
        *,
        router_id: str,
        plaintext_api_key: str,
    ) -> ResolvedModelRouter | None:
        result = await session.execute(
            select(ModelRouter).where(
                ModelRouter.id == router_id,
                ModelRouter.deleted_at.is_(None),
            )
        )
        router = result.scalar_one_or_none()
        if router is None:
            return None
        auth = await self._organization_service.authenticate_api_key(
            session,
            plaintext_key=plaintext_api_key,
            required_scope=ROUTING_API_KEY_SCOPE,
            organization_id=router.organization_id,
        )
        if auth is None:
            return None
        return ResolvedModelRouter(
            organization_id=router.organization_id,
            enabled_models=tuple(router.enabled_models),
            provider_keys=await self._provider_keys(router),
        )

    async def _get_active_router(
        self, session: AsyncSession, organization_id: str, router_id: str
    ) -> ModelRouter:
        record = await session.get(ModelRouter, router_id)
        if (
            record is None
            or record.organization_id != organization_id
            or record.deleted_at is not None
        ):
            raise OrganizationNotFoundError(f"Unknown router {router_id!r}.")
        return record

    def _summary(self, record: ModelRouter) -> ModelRouterSummary:
        return ModelRouterSummary(
            id=record.id,
            name=record.name,
            enabled_models=tuple(record.enabled_models),
            providers=tuple(sorted(record.provider_names)),
            created_by_user_id=record.created_by_user_id,
            created_at=record.created_at,
            updated_at=record.updated_at,
            deleted_at=record.deleted_at,
        )

    async def _provider_keys(self, record: ModelRouter) -> dict[str, str]:
        plaintext = await self._cipher.decrypt(
            record.provider_keys_ciphertext,
            key_name=record.provider_keys_kms_key_name,
        )
        decoded = json.loads(plaintext)
        if not isinstance(decoded, dict):
            raise ValueError("Stored router provider keys must be a JSON object.")
        return _normalize_provider_keys(decoded)


def _normalize_name(value: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError("Router name must be non-empty.")
    return normalized


def _normalize_models(models: list[str]) -> tuple[str, ...]:
    normalized = tuple(
        dict.fromkeys(model.strip() for model in models if model.strip())
    )
    if not normalized:
        raise ValueError("At least one model is required.")
    for model in normalized:
        provider_for_model(model)
    return normalized


def _normalize_provider_keys(provider_keys: dict[str, object]) -> dict[str, str]:
    normalized = _normalize_provider_key_updates(provider_keys)
    if not normalized:
        raise ValueError("At least one provider key is required.")
    return normalized


def _normalize_provider_key_updates(provider_keys: dict[str, object]) -> dict[str, str]:
    normalized: dict[str, str] = {}
    for provider, value in provider_keys.items():
        name = provider.strip().lower()
        if name not in SUPPORTED_ROUTING_PROVIDERS:
            raise ValueError(f"Unsupported routing provider {provider!r}.")
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        if not isinstance(value, str):
            raise ValueError(
                f"Provider key for {_provider_label(name)} must be a string."
            )
        normalized[name] = value.strip()
    return normalized


def _require_keys_for_models(
    models: tuple[str, ...], provider_keys: dict[str, str]
) -> None:
    missing = sorted(
        {provider_for_model(model) for model in models} - set(provider_keys)
    )
    if missing:
        raise ValueError(
            f"Provider key for {_provider_label(missing[0])} is required by the enabled models."
        )


def provider_for_model(model: str) -> str:
    if model.startswith("openai/"):
        return "openai"
    if model.startswith("anthropic/"):
        return "anthropic"
    if model.startswith("openrouter/"):
        return "openrouter"
    raise ValueError(f"Unsupported routing model {model!r}.")


def _provider_label(provider: str) -> str:
    return {
        "openai": "OpenAI",
        "anthropic": "Anthropic",
        "openrouter": "OpenRouter",
    }.get(provider, provider)
