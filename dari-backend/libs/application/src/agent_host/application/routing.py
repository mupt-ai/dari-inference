"""Org-scoped model router management."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
import json
from typing import Literal, Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts.managed_llm import managed_llm_credential_for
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
SUPPORTED_PROVIDER_KEY_SOURCES = {"user", "managed"}
ProviderKeySource = Literal["user", "managed"]


class ManagedProviderKeyResolver(Protocol):
    def managed_key_for(self, name: str) -> str | None: ...


@dataclass(frozen=True, slots=True)
class ModelRouterSummary:
    id: str
    name: str
    enabled_models: tuple[str, ...]
    providers: tuple[str, ...]
    provider_key_sources: dict[str, ProviderKeySource]
    created_by_user_id: str
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None


@dataclass(frozen=True, slots=True)
class ResolvedModelRouter:
    organization_id: str
    enabled_models: tuple[str, ...]
    provider_keys: dict[str, str]
    provider_key_sources: dict[str, ProviderKeySource]


@dataclass(frozen=True, slots=True)
class _StoredProviderCredential:
    source: ProviderKeySource
    key: str | None = None


class ModelRouterService:
    def __init__(
        self,
        *,
        cipher: CredentialCipher,
        organization_service: OrganizationService,
        managed_key_resolver: ManagedProviderKeyResolver | None = None,
    ) -> None:
        self._cipher = cipher
        self._organization_service = organization_service
        self._managed_key_resolver = managed_key_resolver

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
        summaries: list[ModelRouterSummary] = []
        for record in result.scalars():
            summaries.append(await self._summary(record))
        return summaries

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
        return await self._summary(record)

    async def create_router(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
        name: str,
        enabled_models: list[str],
        provider_keys: dict[str, object],
        provider_key_sources: dict[str, object] | None = None,
    ) -> ModelRouterSummary:
        await _require_admin_membership(
            session, organization_id=organization_id, user_id=user_id
        )
        normalized_name = _normalize_name(name)
        normalized_models = _normalize_models(enabled_models)
        provider_credentials = self._build_provider_credentials(
            normalized_models,
            provider_keys,
            provider_key_sources,
            current_credentials=None,
        )
        now = datetime.now(tz=UTC)
        record = ModelRouter(
            id=generate_prefixed_id("rtr"),
            organization_id=organization_id,
            name=normalized_name,
            enabled_models=list(normalized_models),
            provider_names=sorted(provider_credentials),
            provider_keys_ciphertext=await self._encrypt_provider_credentials(
                provider_credentials
            ),
            provider_keys_kms_key_name=self._cipher.key_name,
            created_by_user_id=user_id,
            created_at=now,
            updated_at=now,
            deleted_at=None,
        )
        session.add(record)
        await session.commit()
        return await self._summary(record)

    async def update_router(
        self,
        session: AsyncSession,
        organization_id: str,
        router_id: str,
        *,
        user_id: str,
        name: str,
        enabled_models: list[str],
        provider_keys: dict[str, object],
        provider_key_sources: dict[str, object] | None = None,
    ) -> ModelRouterSummary:
        await _require_admin_membership(
            session, organization_id=organization_id, user_id=user_id
        )
        record = await self._get_active_router(session, organization_id, router_id)
        normalized_models = _normalize_models(enabled_models)
        current_provider_credentials = await self._provider_credentials(record)
        provider_credentials = self._build_provider_credentials(
            normalized_models,
            provider_keys,
            provider_key_sources,
            current_credentials=current_provider_credentials,
        )
        record.name = _normalize_name(name)
        record.enabled_models = list(normalized_models)
        record.provider_names = sorted(provider_credentials)
        record.provider_keys_ciphertext = await self._encrypt_provider_credentials(
            provider_credentials
        )
        record.provider_keys_kms_key_name = self._cipher.key_name
        record.updated_at = datetime.now(tz=UTC)
        await session.commit()
        return await self._summary(record)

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
        return await self._summary(record)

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
        credentials = await self._provider_credentials(router)
        return ResolvedModelRouter(
            organization_id=router.organization_id,
            enabled_models=tuple(router.enabled_models),
            provider_keys=self._resolved_provider_keys(credentials),
            provider_key_sources=_provider_key_sources(credentials),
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

    async def _summary(self, record: ModelRouter) -> ModelRouterSummary:
        credentials = await self._provider_credentials(record)
        return ModelRouterSummary(
            id=record.id,
            name=record.name,
            enabled_models=tuple(record.enabled_models),
            providers=tuple(sorted(record.provider_names)),
            provider_key_sources=_provider_key_sources(credentials),
            created_by_user_id=record.created_by_user_id,
            created_at=record.created_at,
            updated_at=record.updated_at,
            deleted_at=record.deleted_at,
        )

    async def _provider_credentials(
        self, record: ModelRouter
    ) -> dict[str, _StoredProviderCredential]:
        plaintext = await self._cipher.decrypt(
            record.provider_keys_ciphertext,
            key_name=record.provider_keys_kms_key_name,
        )
        decoded = json.loads(plaintext)
        if not isinstance(decoded, dict):
            raise ValueError(
                "Stored router provider credentials must be a JSON object."
            )
        return _normalize_stored_provider_credentials(decoded)

    async def _encrypt_provider_credentials(
        self, credentials: dict[str, _StoredProviderCredential]
    ) -> str:
        return await self._cipher.encrypt(
            json.dumps(_dump_provider_credentials(credentials))
        )

    def _build_provider_credentials(
        self,
        models: tuple[str, ...],
        provider_keys: dict[str, object],
        provider_key_sources: dict[str, object] | None,
        *,
        current_credentials: dict[str, _StoredProviderCredential] | None,
    ) -> dict[str, _StoredProviderCredential]:
        provider_key_updates = _normalize_provider_key_updates(provider_keys)
        source_updates = _normalize_provider_key_sources(provider_key_sources)
        if (
            current_credentials is None
            and not provider_key_updates
            and not source_updates
        ):
            raise ValueError("At least one provider key is required.")

        current = current_credentials or {}
        credentials: dict[str, _StoredProviderCredential] = {}
        for provider in sorted(_providers_for_models(models)):
            credentials[provider] = self._credential_from_input(
                provider,
                key_update=provider_key_updates.get(provider),
                source_update=source_updates.get(provider),
                current=current.get(provider),
            )
        return credentials

    def _credential_from_input(
        self,
        provider: str,
        *,
        key_update: str | None,
        source_update: ProviderKeySource | None,
        current: _StoredProviderCredential | None,
    ) -> _StoredProviderCredential:
        source = _selected_provider_key_source(
            key_update=key_update,
            source_update=source_update,
            current=current,
        )
        if source == "managed":
            if current is None or current.source != "managed":
                self._require_managed_provider_key(provider)
            return _StoredProviderCredential(source="managed")
        if key_update is not None:
            return _StoredProviderCredential(source="user", key=key_update)
        if current is not None and current.source == "user" and current.key is not None:
            return current
        raise ValueError(
            f"Provider key for {_provider_label(provider)} is required by the enabled models."
        )

    def _resolved_provider_keys(
        self, credentials: dict[str, _StoredProviderCredential]
    ) -> dict[str, str]:
        return {
            provider: self._resolved_provider_key(provider, credential)
            for provider, credential in credentials.items()
        }

    def _resolved_provider_key(
        self, provider: str, credential: _StoredProviderCredential
    ) -> str:
        if credential.source == "user":
            if credential.key is None:
                raise ValueError(
                    f"Stored router provider key for {_provider_label(provider)} is missing."
                )
            return credential.key
        managed_key = self._managed_provider_key(provider)
        if managed_key is None:
            raise ValueError(
                f"Dari-managed {_provider_label(provider)} provider key is not configured."
            )
        return managed_key

    def _require_managed_provider_key(self, provider: str) -> str:
        managed_key = self._managed_provider_key(provider)
        if managed_key is None:
            raise ValueError(
                f"Dari-managed {_provider_label(provider)} provider key is not configured."
            )
        return managed_key

    def _managed_provider_key(self, provider: str) -> str | None:
        if self._managed_key_resolver is None:
            return None
        managed_credential = managed_llm_credential_for(provider, "")
        value = self._managed_key_resolver.managed_key_for(managed_credential.name)
        if not isinstance(value, str) or not value.strip():
            return None
        return value.strip()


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


def _normalize_provider_key_sources(
    provider_key_sources: dict[str, object] | None,
) -> dict[str, ProviderKeySource]:
    if provider_key_sources is None:
        return {}
    normalized: dict[str, ProviderKeySource] = {}
    for provider, value in provider_key_sources.items():
        name = provider.strip().lower()
        if name not in SUPPORTED_ROUTING_PROVIDERS:
            raise ValueError(f"Unsupported routing provider {provider!r}.")
        if not isinstance(value, str):
            raise ValueError(
                f"Provider key source for {_provider_label(name)} must be 'user' or 'managed'."
            )
        source = value.strip().lower()
        if source not in SUPPORTED_PROVIDER_KEY_SOURCES:
            raise ValueError(
                f"Provider key source for {_provider_label(name)} must be 'user' or 'managed'."
            )
        normalized[name] = "managed" if source == "managed" else "user"
    return normalized


def _normalize_stored_provider_credentials(
    stored: dict[str, object],
) -> dict[str, _StoredProviderCredential]:
    normalized: dict[str, _StoredProviderCredential] = {}
    for provider, value in stored.items():
        name = provider.strip().lower()
        if name not in SUPPORTED_ROUTING_PROVIDERS:
            raise ValueError(f"Unsupported routing provider {provider!r}.")
        if isinstance(value, str):
            key = value.strip()
            if key:
                normalized[name] = _StoredProviderCredential(source="user", key=key)
            continue
        if not isinstance(value, dict):
            raise ValueError(
                f"Stored router provider credential for {_provider_label(name)} must be a string or object."
            )
        raw_source = value.get("source")
        if not isinstance(raw_source, str):
            raise ValueError(
                f"Stored router provider credential for {_provider_label(name)} is missing source."
            )
        source = raw_source.strip().lower()
        if source not in SUPPORTED_PROVIDER_KEY_SOURCES:
            raise ValueError(
                f"Stored router provider credential for {_provider_label(name)} has an unsupported source."
            )
        if source == "managed":
            normalized[name] = _StoredProviderCredential(source="managed")
            continue
        raw_key = value.get("key")
        if not isinstance(raw_key, str) or not raw_key.strip():
            raise ValueError(
                f"Stored router provider key for {_provider_label(name)} is missing."
            )
        normalized[name] = _StoredProviderCredential(
            source="user",
            key=raw_key.strip(),
        )
    if not normalized:
        raise ValueError("At least one provider key is required.")
    return normalized


def _dump_provider_credentials(
    credentials: dict[str, _StoredProviderCredential],
) -> dict[str, dict[str, str]]:
    serialized: dict[str, dict[str, str]] = {}
    for provider in sorted(credentials):
        credential = credentials[provider]
        if credential.source == "managed":
            serialized[provider] = {"source": "managed"}
            continue
        if credential.key is None:
            raise ValueError(
                f"Provider key for {_provider_label(provider)} is required by the enabled models."
            )
        serialized[provider] = {"source": "user", "key": credential.key}
    return serialized


def _provider_key_sources(
    credentials: dict[str, _StoredProviderCredential],
) -> dict[str, ProviderKeySource]:
    return {provider: credentials[provider].source for provider in sorted(credentials)}


def _selected_provider_key_source(
    *,
    key_update: str | None,
    source_update: ProviderKeySource | None,
    current: _StoredProviderCredential | None,
) -> ProviderKeySource:
    if source_update is not None:
        return source_update
    if key_update is not None:
        return "user"
    if current is not None:
        return current.source
    return "user"


def _providers_for_models(models: tuple[str, ...]) -> set[str]:
    return {provider_for_model(model) for model in models}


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
