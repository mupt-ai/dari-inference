"""Org-scoped model router management."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
import hashlib
import json
import re
from collections.abc import Callable
from typing import Any, Literal, Protocol

from sqlalchemy import and_, delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import (
    ClientHarness,
    DEFAULT_ROUTER_ALIAS,
    REASONING_EFFORT_VALUES,
    ROUTER_EVAL_IMPORTS_MAX_COUNT,
    ROUTER_PRIMARY_RETRIES_DEFAULT,
    ROUTER_PRIMARY_RETRIES_MAX,
    ReasoningEffort,
    RoutingRequestBlobFormat,
    RouterTemplateStoredConfigBody,
    ResolvedOrganizationCredential,
    SubscriptionOAuthProvider,
)
from agent_host.contracts.managed_llm import managed_llm_credential_for_provider
from agent_host.db import (
    Eval,
    EvalScore,
    ModelRouter,
    ModelRouterEnabledModel,
    ModelRouterEvalImport,
    ModelRouterProviderCredentialBinding,
    Organization,
    OrganizationCredential,
    RoutingPrefixEntry,
    RoutingRequest,
)
from agent_host.domain import generate_prefixed_id
from agent_host.execution import ObjectStore
from agent_host.observability import capture_async as capture_event

from .credentials import CredentialCipher
from .custom_router_config import CustomRouterConfig
from .eval_scores import visible_eval_score_count, visible_eval_scores_by_eval
from .errors import (
    EvalNotFoundError,
    OrganizationCredentialNotFoundError,
    OrganizationNotFoundError,
    PersonalSubscriptionUnavailableError,
)
from .organizations import (
    API_KEY_TYPE_ROUTING,
    OrganizationService,
    _require_admin_membership,
)
from .routing_model_catalog import (
    RouterModelCatalogEntry,
    RouterModelCatalogGroup,
    RouterModelCost,
    RouterModelExecutionConfig,
    delete_custom_router_model,
    list_router_model_catalog,
    normalize_router_model_thinking_level,
    normalize_provider_name,
    normalize_model_provider_bindings,
    provider_for_model,
    provider_label,
    router_model_thinking_level_alias_rank,
    router_model_execution_configs,
    router_model_ids,
    upsert_custom_router_model,
)
from .routing_request_blobs import routing_request_blob_format

SUPPORTED_PROVIDER_KEY_SOURCES = {"user", "managed"}
ProviderKeySource = Literal["user", "managed"]
# Routers are configured with a user or managed key, but a personal
# subscription can serve the request instead; that traffic carries no
# per-token charge, so it is resolved and reported as its own source.
ResolvedProviderKeySource = Literal["user", "managed", "subscription"]

# Provider prompt caches expire after ~5 minutes; older prefix entries are
# useless for warmth prediction. The routing runtime applies this window
# per-hit (entries older than it are identity-only), so it must stay in sync
# with PREFIX_WARMTH_WINDOW_MS in dari-router/src/cache_behavior.ts.
ROUTING_PREFIX_FRESHNESS = timedelta(minutes=5)
# Conversation identity outlives cache warmth: resolve returns entries up to
# this age so a continuation after a pause (or a long generation + tool run)
# still recovers its conversation id and previous decision. Must stay below
# ROUTING_PREFIX_RETENTION, which physically deletes rows.
ROUTING_CONVERSATION_LOOKBACK = timedelta(minutes=30)

ROUTING_STRATEGY_SLM = "slm"
ROUTING_STRATEGY_CUSTOM = "custom"
SUPPORTED_ROUTING_STRATEGIES = {
    ROUTING_STRATEGY_SLM,
    ROUTING_STRATEGY_CUSTOM,
}
ROUTER_REQUESTS_DEFAULT_LIMIT = 20
ROUTER_REQUESTS_MAX_LIMIT = 100


class ManagedProviderKeyResolver(Protocol):
    def managed_key_for(self, name: str) -> str | None: ...


class OrganizationCredentialValueResolver(Protocol):
    async def resolve_user_oauth(
        self,
        user_id: str,
        provider: SubscriptionOAuthProvider,
        *,
        touch_last_used: bool = True,
    ) -> ResolvedOrganizationCredential: ...

    async def resolve_by_id(
        self,
        organization_id: str,
        credential_id: str,
        *,
        touch_last_used: bool = True,
    ) -> ResolvedOrganizationCredential: ...


@dataclass(frozen=True, slots=True)
class ModelRouterEvalSummary:
    id: str
    name: str
    description: str | None
    min_score: float
    max_score: float
    row_count: int


@dataclass(frozen=True, slots=True)
class ModelRouterSummary:
    id: str
    name: str
    is_default: bool
    enabled_models: tuple[str, ...]
    model_providers: dict[str, str]
    providers: tuple[str, ...]
    provider_key_sources: dict[str, ProviderKeySource]
    provider_credential_ids: dict[str, str]
    provider_auth: dict[str, dict[str, str]]
    zdr: bool
    evals: tuple[ModelRouterEvalSummary, ...]
    created_by_user_id: str
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None
    routing_strategy: str = ROUTING_STRATEGY_SLM
    custom_config: CustomRouterConfig | None = None
    model_thinking_levels: dict[str, list[str]] = field(default_factory=dict)
    model_output_token_overrides: dict[str, dict[str, int]] = field(
        default_factory=dict
    )
    fast_models: tuple[str, ...] = ()
    speculative_routing: bool = True
    primary_retries: int = ROUTER_PRIMARY_RETRIES_DEFAULT
    model_fallback_enabled: bool = True
    fallback_requires_different_provider: bool = True
    personal_oauth_enabled: bool = True
    personal_oauth_fallback_enabled: bool = True
    eval_score_imputation: bool = False
    image_capability_filtering: bool = True
    lease_context_enabled: bool = True


async def normalize_router_template_configuration(
    session: AsyncSession,
    *,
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
) -> RouterTemplateStoredConfigBody:
    """Validate a credential-free router template against global resources."""
    normalized_models = _normalize_models(
        enabled_models,
        catalog_model_ids=await router_model_ids(session),
    )
    normalized_model_providers = await normalize_model_provider_bindings(
        session,
        normalized_models,
        organization_id=None,
        model_providers=model_providers,
    )
    normalized_eval_ids = _normalize_eval_ids(eval_ids)
    if normalized_eval_ids:
        result = await session.execute(
            select(Eval.id).where(
                Eval.id.in_(normalized_eval_ids),
                Eval.organization_id.is_(None),
                Eval.deleted_at.is_(None),
            )
        )
        visible_eval_ids = set(result.scalars())
        for eval_id in normalized_eval_ids:
            if eval_id not in visible_eval_ids:
                raise EvalNotFoundError(
                    f"Router templates can only use public evals; unknown public eval {eval_id!r}."
                )
    model_configs = await router_model_execution_configs(
        session,
        normalized_models,
        model_providers=normalized_model_providers,
    )
    if _custom_provider_credential_ids(model_configs):
        raise ValueError("Router templates cannot use custom models.")
    normalized_model_thinking_levels = _normalize_model_thinking_levels(
        model_thinking_levels,
        models=normalized_models,
        model_configs=model_configs,
    )
    normalized_fast_models = _normalize_fast_models(
        fast_models,
        models=normalized_models,
        model_configs=model_configs,
    )
    strategy, normalized_custom_config = _resolve_routing_strategy_config(
        routing_strategy=routing_strategy,
        custom_config=custom_config,
        current_strategy=None,
        current_custom_config=None,
        model_thinking_levels=normalized_model_thinking_levels,
    )
    managed_key_support = _provider_managed_key_support(model_configs)
    provider_key_sources: dict[str, ProviderKeySource] = {
        provider: "managed" if managed_key_support.get(provider, False) else "user"
        for provider in sorted(set(normalized_model_providers.values()))
    }
    return RouterTemplateStoredConfigBody(
        enabled_models=list(normalized_models),
        model_providers=normalized_model_providers,
        provider_key_sources=provider_key_sources,
        eval_ids=list(normalized_eval_ids),
        routing_strategy=strategy,
        custom_config=(
            normalized_custom_config.to_json()
            if normalized_custom_config is not None
            else None
        ),
        model_thinking_levels=normalized_model_thinking_levels,
        fast_models=list(normalized_fast_models),
        speculative_routing=speculative_routing,
        primary_retries=_normalize_primary_retries(primary_retries),
        model_fallback_enabled=model_fallback_enabled,
        fallback_requires_different_provider=fallback_requires_different_provider,
        personal_oauth_enabled=personal_oauth_enabled,
        personal_oauth_fallback_enabled=personal_oauth_fallback_enabled,
        eval_score_imputation=eval_score_imputation,
    )


@dataclass(frozen=True, slots=True)
class ResolvedRouterEvalScore:
    model_id: str
    score: float
    notes: str | None
    thinking_level: str | None = None


@dataclass(frozen=True, slots=True)
class ResolvedRouterEval:
    id: str
    name: str
    description: str | None
    min_score: float
    max_score: float
    scores: tuple[ResolvedRouterEvalScore, ...]


@dataclass(frozen=True, slots=True)
class ResolvedRoutingPrefixHit:
    hash: str
    # Client-durable variant of the chain hash (reasoning, item ids, and
    # provider-specific canonicalization excluded); None on entries written
    # before the loose tier existed.
    loose_hash: str | None
    conversation_id: str
    model: str
    next_model: str | None
    next_reasoning_effort: str | None
    message_depth: int
    prompt_tokens: int
    benchmark_replay_depth: int | None
    input_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    tool_choice_fp: str
    response_format_fp: str
    reasoning_bucket: str | None
    lease_turns_remaining: int | None
    pending_lease_model: str | None
    pending_lease_reasoning_effort: str | None
    pending_lease_turns: int | None
    pending_lease_reason: str | None
    pending_lease_output_text: str | None
    reason: str | None
    updated_at: datetime
    provider: str | None = None
    provider_block_depth: int | None = None
    prompt_anchor_depth: int | None = None


@dataclass(frozen=True, slots=True)
class ResolvedModelRouter:
    organization_id: str
    api_key_id: str | None
    attributed_user_id: str | None
    enabled_models: tuple[str, ...]
    provider_keys: dict[str, str]
    provider_auth: dict[str, dict[str, str | None]]
    provider_key_sources: dict[str, ResolvedProviderKeySource]
    zdr: bool
    evals: tuple[ResolvedRouterEval, ...]
    router_id: str
    prefix_hits: tuple[ResolvedRoutingPrefixHit, ...] = ()
    routing_strategy: str = ROUTING_STRATEGY_SLM
    custom_config: CustomRouterConfig | None = None
    model_thinking_levels: dict[str, list[str]] = field(default_factory=dict)
    fast_models: tuple[str, ...] = ()
    model_prices: dict[str, RouterModelCost] = field(default_factory=dict)
    model_configs: dict[str, RouterModelExecutionConfig] = field(default_factory=dict)
    speculative_routing: bool = True
    primary_retries: int = ROUTER_PRIMARY_RETRIES_DEFAULT
    model_fallback_enabled: bool = True
    fallback_requires_different_provider: bool = True
    eval_score_imputation: bool = False
    image_capability_filtering: bool = True
    lease_context_enabled: bool = True


@dataclass(frozen=True, slots=True)
class RouterRequestUsageSummary:
    input_tokens: int | None
    cache_read_tokens: int | None
    cache_write_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None
    input_cost_usd: str | None
    cache_read_cost_usd: str | None
    cache_write_cost_usd: str | None
    output_cost_usd: str | None
    total_cost_usd: str | None
    pricing_known: bool | None


@dataclass(frozen=True, slots=True)
class RouterRequestSelectorSummary:
    model: str | None
    candidate_models: object | None
    evals: object | None
    cost_estimates: object | None
    previous_model: str | None
    reason: str | None
    usage: RouterRequestUsageSummary | None


@dataclass(frozen=True, slots=True)
class RouterRequestProviderSummary:
    stop_reason: str | None
    usage: RouterRequestUsageSummary | None


@dataclass(frozen=True, slots=True)
class RouterRequestStoredContentSummary:
    client_request: bool
    client_response: bool
    selector_prompt: bool
    selector_output: bool


@dataclass(frozen=True, slots=True)
class RouterRequestSummary:
    id: str
    request_id: str
    client_request_id: str | None
    api_key_id: str | None
    attributed_user_id: str | None
    routing_strategy: str
    prefix_match_depth: int | None
    prefix_warm_tokens: int | None
    stream: bool
    zdr: bool
    status: str
    error_code: str | None
    error_message: str | None
    message_count: int
    has_tools: bool
    request_metadata: dict[str, Any]
    selected_model: str | None
    selected_reasoning_effort: ReasoningEffort | None
    selected_provider: str | None
    provider_key_source: str | None
    selector: RouterRequestSelectorSummary | None
    decision_details: dict[str, Any]
    provider: RouterRequestProviderSummary | None
    stored_content: RouterRequestStoredContentSummary
    client_request_format: RoutingRequestBlobFormat | None
    selector_latency_ms: int | None
    provider_latency_ms: int | None
    total_latency_ms: int | None
    received_at: datetime
    completed_at: datetime | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class RouterRequestPage:
    requests: tuple[RouterRequestSummary, ...]
    limit: int
    offset: int
    next_offset: int | None


@dataclass(frozen=True, slots=True)
class RouterRequestClientPayload:
    """Normalized client request payload streamed from the routing blob store."""

    content_type: str
    chunks: AsyncIterator[bytes]
    request_format: RoutingRequestBlobFormat | None = None


@dataclass(frozen=True, slots=True)
class _AwsSigV4ProviderAuth:
    access_key_id: str
    secret_access_key: str
    session_token: str | None
    region: str


@dataclass(frozen=True, slots=True)
class _StoredProviderCredential:
    source: ResolvedProviderKeySource
    key: str | None = None
    credential_id: str | None = None
    aws_sigv4: _AwsSigV4ProviderAuth | None = None
    oauth_provider: SubscriptionOAuthProvider | None = None


class ModelRouterService:
    def __init__(
        self,
        *,
        cipher: CredentialCipher,
        organization_service: OrganizationService,
        managed_key_resolver: ManagedProviderKeyResolver | None = None,
        organization_credential_resolver: OrganizationCredentialValueResolver
        | None = None,
        object_store: ObjectStore | None = None,
    ) -> None:
        self._cipher = cipher
        self._organization_service = organization_service
        self._managed_key_resolver = managed_key_resolver
        self._organization_credential_resolver = organization_credential_resolver
        self._object_store = object_store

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
            summaries.append(await self._summary(session, record))
        return summaries

    async def list_model_catalog(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
    ) -> tuple[RouterModelCatalogGroup, ...]:
        await _require_admin_membership(
            session, organization_id=organization_id, user_id=user_id
        )
        return await list_router_model_catalog(session, organization_id=organization_id)

    async def upsert_custom_model(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
        model: RouterModelCatalogEntry,
    ) -> RouterModelCatalogGroup:
        await _require_admin_membership(
            session, organization_id=organization_id, user_id=user_id
        )
        return await upsert_custom_router_model(session, organization_id, model)

    async def delete_custom_model(
        self,
        session: AsyncSession,
        organization_id: str,
        model_id: str,
        *,
        user_id: str,
    ) -> None:
        await _require_admin_membership(
            session, organization_id=organization_id, user_id=user_id
        )
        deleted = await delete_custom_router_model(session, organization_id, model_id)
        if not deleted:
            raise OrganizationNotFoundError(
                f"Unknown custom router model {model_id!r}."
            )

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
        return await self._summary(session, record)

    async def list_router_requests(
        self,
        session: AsyncSession,
        organization_id: str,
        router_id: str,
        *,
        user_id: str,
        limit: int = ROUTER_REQUESTS_DEFAULT_LIMIT,
        offset: int = 0,
    ) -> RouterRequestPage:
        await _require_admin_membership(
            session, organization_id=organization_id, user_id=user_id
        )
        router = await self._get_active_router(session, organization_id, router_id)
        limit = _validate_request_limit(limit)
        offset = _validate_request_offset(offset)
        result = await session.execute(
            select(RoutingRequest)
            .where(
                RoutingRequest.organization_id == organization_id,
                RoutingRequest.router_id == router.id,
            )
            .order_by(RoutingRequest.created_at.desc(), RoutingRequest.id.desc())
            .offset(offset)
            .limit(limit + 1)
        )
        records = list(result.scalars())
        has_more = len(records) > limit
        return RouterRequestPage(
            requests=tuple(
                _router_request_summary(record) for record in records[:limit]
            ),
            limit=limit,
            offset=offset,
            next_offset=(offset + limit if has_more else None),
        )

    async def get_router_request_client_payload(
        self,
        session: AsyncSession,
        organization_id: str,
        router_id: str,
        request_id: str,
        *,
        user_id: str,
    ) -> RouterRequestClientPayload:
        return await self._get_router_request_blob(
            session,
            organization_id,
            router_id,
            request_id,
            user_id=user_id,
            kind="client request payload",
            key=lambda record: record.request_blob_key,
            content_type="application/json",
            include_request_format=True,
        )

    async def get_router_request_selector_output(
        self,
        session: AsyncSession,
        organization_id: str,
        router_id: str,
        request_id: str,
        *,
        user_id: str,
    ) -> RouterRequestClientPayload:
        return await self._get_router_request_blob(
            session,
            organization_id,
            router_id,
            request_id,
            user_id=user_id,
            kind="selector output",
            key=lambda record: record.selector_output_blob_key,
            content_type="text/plain; charset=utf-8",
        )

    async def _get_router_request_blob(
        self,
        session: AsyncSession,
        organization_id: str,
        router_id: str,
        request_id: str,
        *,
        user_id: str,
        kind: str,
        key: Callable[[RoutingRequest], str | None],
        content_type: str,
        include_request_format: bool = False,
    ) -> RouterRequestClientPayload:
        await _require_admin_membership(
            session, organization_id=organization_id, user_id=user_id
        )
        router = await self._get_active_router(session, organization_id, router_id)
        record = await session.get(RoutingRequest, request_id)
        if (
            record is None
            or record.organization_id != organization_id
            or record.router_id != router.id
        ):
            raise OrganizationNotFoundError(f"Unknown routing request {request_id!r}.")
        object_key = key(record)
        if record.blob_bucket is None or object_key is None:
            raise OrganizationNotFoundError(
                f"No {kind} is stored for this routing request."
            )
        if self._object_store is None:
            raise RuntimeError(
                "Object store is not configured for routing request payloads."
            )
        chunks = self._object_store.read_object_chunks(
            bucket=record.blob_bucket,
            object_key=object_key,
        )
        # read_object_chunks is lazy: a missing blob only raises on first
        # iteration, which inside StreamingResponse is after the 200 status
        # has been sent. Prime the first chunk so it surfaces as 404 here.
        try:
            first_chunk: bytes | None = await anext(chunks)
        except StopAsyncIteration:
            first_chunk = None
        except FileNotFoundError as exc:
            raise OrganizationNotFoundError(
                f"No {kind} is stored for this routing request."
            ) from exc
        return RouterRequestClientPayload(
            content_type=content_type,
            chunks=_prepend_chunk(first_chunk, chunks),
            request_format=(
                routing_request_blob_format(record) if include_request_format else None
            ),
        )

    async def create_router(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
        name: str,
        enabled_models: list[str],
        provider_keys: dict[str, object],
        provider_credential_ids: dict[str, object] | None = None,
        provider_auth: dict[str, object] | None = None,
        provider_key_sources: dict[str, object] | None = None,
        eval_ids: list[str] | None = None,
        model_providers: dict[str, str] | None = None,
        routing_strategy: str | None = None,
        custom_config: dict[str, object] | None = None,
        model_thinking_levels: dict[str, list[str]] | None = None,
        model_output_token_overrides: dict[str, dict[str, int]] | None = None,
        fast_models: list[str] | None = None,
        speculative_routing: bool | None = None,
        primary_retries: int | None = None,
        model_fallback_enabled: bool | None = None,
        fallback_requires_different_provider: bool | None = None,
        personal_oauth_enabled: bool | None = None,
        personal_oauth_fallback_enabled: bool | None = None,
        eval_score_imputation: bool | None = None,
        image_capability_filtering: bool | None = None,
        lease_context_enabled: bool | None = None,
    ) -> ModelRouterSummary:
        await _require_admin_membership(
            session, organization_id=organization_id, user_id=user_id
        )
        normalized_name = _normalize_name(name)
        catalog_model_ids = await router_model_ids(
            session, organization_id=organization_id
        )
        normalized_models = _normalize_models(
            enabled_models,
            catalog_model_ids=catalog_model_ids,
        )
        normalized_eval_ids = _normalize_eval_ids(eval_ids)
        normalized_model_providers = await normalize_model_provider_bindings(
            session,
            normalized_models,
            organization_id=organization_id,
            model_providers=model_providers,
        )
        model_configs = await router_model_execution_configs(
            session,
            normalized_models,
            organization_id=organization_id,
            model_providers=normalized_model_providers,
        )
        normalized_model_thinking_levels = _normalize_model_thinking_levels(
            model_thinking_levels,
            models=normalized_models,
            model_configs=model_configs,
        )
        normalized_output_token_overrides = _normalize_model_output_token_overrides(
            model_output_token_overrides,
            models=normalized_models,
            model_thinking_levels=normalized_model_thinking_levels,
        )
        normalized_fast_models = _normalize_fast_models(
            fast_models,
            models=normalized_models,
            model_configs=model_configs,
        )
        strategy, custom_config = _resolve_routing_strategy_config(
            routing_strategy=routing_strategy,
            custom_config=custom_config,
            current_strategy=None,
            current_custom_config=None,
            model_thinking_levels=normalized_model_thinking_levels,
        )
        custom_key_providers = set(_custom_provider_credential_ids(model_configs))
        (
            direct_provider_keys,
            selected_provider_credentials,
        ) = await self._provider_credential_updates(
            session,
            organization_id=organization_id,
            provider_keys=provider_keys,
            provider_credential_ids=provider_credential_ids,
            provider_auth=provider_auth,
        )
        provider_credentials = self._build_provider_credentials(
            tuple(normalized_model_providers.values()),
            direct_provider_keys,
            provider_key_sources,
            provider_credential_updates=selected_provider_credentials,
            managed_key_support=_provider_managed_key_support(model_configs),
            custom_key_providers=custom_key_providers,
            current_credentials=None,
        )
        now = datetime.now(tz=UTC)
        record = ModelRouter(
            id=generate_prefixed_id("rtr"),
            organization_id=organization_id,
            name=normalized_name,
            is_default=False,
            provider_names=sorted(set(normalized_model_providers.values())),
            provider_keys_ciphertext=await self._encrypt_provider_credentials(
                provider_credentials
            ),
            provider_keys_kms_key_name=self._cipher.key_name,
            routing_strategy=strategy,
            custom_config_json=(
                custom_config.to_json() if custom_config is not None else None
            ),
            model_thinking_levels=normalized_model_thinking_levels,
            model_output_token_overrides=(normalized_output_token_overrides or None),
            speculative_routing=_stored_speculative_routing(
                requested=speculative_routing,
                current=None,
            ),
            primary_retries=_normalize_primary_retries(primary_retries),
            model_fallback_enabled=(
                True if model_fallback_enabled is None else model_fallback_enabled
            ),
            fallback_requires_different_provider=(
                True
                if fallback_requires_different_provider is None
                else fallback_requires_different_provider
            ),
            personal_oauth_enabled=(
                True if personal_oauth_enabled is None else personal_oauth_enabled
            ),
            personal_oauth_fallback_enabled=(
                True
                if personal_oauth_fallback_enabled is None
                else personal_oauth_fallback_enabled
            ),
            eval_score_imputation=(
                False if eval_score_imputation is None else eval_score_imputation
            ),
            image_capability_filtering=(
                True
                if image_capability_filtering is None
                else image_capability_filtering
            ),
            lease_context_enabled=(
                True if lease_context_enabled is None else lease_context_enabled
            ),
            zdr=False,
            created_by_user_id=user_id,
            created_at=now,
            updated_at=now,
            deleted_at=None,
        )
        session.add(record)
        await session.flush()
        provider_credentials = await self._replace_provider_credential_bindings(
            session,
            record=record,
            credentials=provider_credentials,
            user_id=user_id,
        )
        record.provider_keys_ciphertext = await self._encrypt_provider_credentials(
            _legacy_compatible_provider_credentials(provider_credentials)
        )
        record.provider_keys_kms_key_name = self._cipher.key_name
        await _replace_router_enabled_models(
            session,
            router_id=record.id,
            model_ids=normalized_models,
            model_providers=normalized_model_providers,
            fast_model_ids=normalized_fast_models,
        )
        await self._replace_router_eval_imports(
            session,
            router_id=record.id,
            organization_id=organization_id,
            eval_ids=normalized_eval_ids,
            created_at=now,
        )
        await session.commit()
        await capture_event(
            "router.created",
            distinct_id=user_id,
            organization_id=organization_id,
            properties={
                "router_id": record.id,
                "router_name": record.name,
                "routing_strategy": strategy,
                "enabled_models": list(normalized_models),
                "enabled_model_count": len(normalized_models),
                "fast_model_count": len(normalized_fast_models),
                "eval_count": len(normalized_eval_ids),
                "provider_names": list(record.provider_names),
                "has_custom_config": custom_config is not None,
                "speculative_routing": record.speculative_routing,
                "primary_retries": record.primary_retries,
                "model_fallback_enabled": record.model_fallback_enabled,
                "fallback_requires_different_provider": (
                    record.fallback_requires_different_provider
                ),
                "personal_oauth_enabled": record.personal_oauth_enabled,
                "personal_oauth_fallback_enabled": (
                    record.personal_oauth_fallback_enabled
                ),
                "eval_score_imputation": record.eval_score_imputation,
                "image_capability_filtering": record.image_capability_filtering,
                "lease_context_enabled": record.lease_context_enabled,
            },
        )
        return await self._summary(session, record)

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
        provider_credential_ids: dict[str, object] | None = None,
        provider_auth: dict[str, object] | None = None,
        provider_key_sources: dict[str, object] | None = None,
        eval_ids: list[str] | None = None,
        model_providers: dict[str, str] | None = None,
        routing_strategy: str | None = None,
        custom_config: dict[str, object] | None = None,
        model_thinking_levels: dict[str, list[str]] | None = None,
        model_output_token_overrides: dict[str, dict[str, int]] | None = None,
        fast_models: list[str] | None = None,
        speculative_routing: bool | None = None,
        primary_retries: int | None = None,
        model_fallback_enabled: bool | None = None,
        fallback_requires_different_provider: bool | None = None,
        personal_oauth_enabled: bool | None = None,
        personal_oauth_fallback_enabled: bool | None = None,
        eval_score_imputation: bool | None = None,
        image_capability_filtering: bool | None = None,
        lease_context_enabled: bool | None = None,
    ) -> ModelRouterSummary:
        await _require_admin_membership(
            session, organization_id=organization_id, user_id=user_id
        )
        record = await self._get_active_router(session, organization_id, router_id)
        catalog_model_ids = await router_model_ids(
            session, organization_id=organization_id
        )
        current_model_settings = await _router_model_settings_for(session, record.id)
        current_models = tuple(model for model, _, _ in current_model_settings)
        current_model_providers = {
            model: provider for model, provider, _ in current_model_settings
        }
        current_fast_models = tuple(
            model for model, _, fast_mode in current_model_settings if fast_mode
        )
        normalized_models = _normalize_models(
            enabled_models,
            existing_models=current_models,
            catalog_model_ids=catalog_model_ids,
        )
        normalized_eval_ids = (
            _normalize_eval_ids(eval_ids)
            if eval_ids is not None
            else await self._current_router_eval_ids(session, record.id)
        )
        current_provider_credentials = await self._provider_credentials(session, record)
        requested_model_providers = model_providers
        if requested_model_providers is None:
            default_model_providers = await normalize_model_provider_bindings(
                session,
                normalized_models,
                organization_id=organization_id,
                model_providers=None,
            )
            requested_model_providers = {
                model: current_model_providers.get(
                    model, default_model_providers[model]
                )
                for model in normalized_models
            }
        normalized_model_providers = await normalize_model_provider_bindings(
            session,
            normalized_models,
            organization_id=organization_id,
            model_providers=requested_model_providers,
        )
        model_configs = await router_model_execution_configs(
            session,
            normalized_models,
            organization_id=organization_id,
            model_providers=normalized_model_providers,
        )
        normalized_model_thinking_levels = _normalize_model_thinking_levels(
            model_thinking_levels,
            models=normalized_models,
            model_configs=model_configs,
            current=record.model_thinking_levels,
        )
        normalized_output_token_overrides = _normalize_model_output_token_overrides(
            model_output_token_overrides,
            models=normalized_models,
            model_thinking_levels=normalized_model_thinking_levels,
            current=record.model_output_token_overrides,
        )
        normalized_fast_models = _normalize_fast_models(
            fast_models,
            models=normalized_models,
            model_configs=model_configs,
            current=current_fast_models,
        )
        strategy, custom_config = _resolve_routing_strategy_config(
            routing_strategy=routing_strategy,
            custom_config=custom_config,
            current_strategy=record.routing_strategy,
            current_custom_config=_stored_custom_router_config(
                record.custom_config_json,
                model_configs=model_configs,
            ),
            model_thinking_levels=normalized_model_thinking_levels,
        )
        custom_key_providers = set(_custom_provider_credential_ids(model_configs))
        (
            direct_provider_keys,
            selected_provider_credentials,
        ) = await self._provider_credential_updates(
            session,
            organization_id=organization_id,
            provider_keys=provider_keys,
            provider_credential_ids=provider_credential_ids,
            provider_auth=_merge_provider_auth_updates(
                provider_auth,
                current=current_provider_credentials,
            ),
        )
        provider_credentials = self._build_provider_credentials(
            tuple(normalized_model_providers.values()),
            direct_provider_keys,
            provider_key_sources,
            provider_credential_updates=selected_provider_credentials,
            managed_key_support=_provider_managed_key_support(model_configs),
            custom_key_providers=custom_key_providers,
            current_credentials=current_provider_credentials,
        )
        record.name = _normalize_name(name)
        await _replace_router_enabled_models(
            session,
            router_id=record.id,
            model_ids=normalized_models,
            model_providers=normalized_model_providers,
            fast_model_ids=normalized_fast_models,
        )
        record.provider_names = sorted(set(normalized_model_providers.values()))
        provider_credentials = await self._replace_provider_credential_bindings(
            session,
            record=record,
            credentials=provider_credentials,
            user_id=user_id,
        )
        record.provider_keys_ciphertext = await self._encrypt_provider_credentials(
            _legacy_compatible_provider_credentials(provider_credentials)
        )
        record.provider_keys_kms_key_name = self._cipher.key_name
        record.routing_strategy = strategy
        record.custom_config_json = (
            custom_config.to_json() if custom_config is not None else None
        )
        record.model_thinking_levels = normalized_model_thinking_levels
        record.model_output_token_overrides = normalized_output_token_overrides or None
        record.speculative_routing = _stored_speculative_routing(
            requested=speculative_routing,
            current=record.speculative_routing,
        )
        record.primary_retries = _normalize_primary_retries(
            primary_retries,
            current=record.primary_retries,
        )
        if model_fallback_enabled is not None:
            record.model_fallback_enabled = model_fallback_enabled
        if fallback_requires_different_provider is not None:
            record.fallback_requires_different_provider = (
                fallback_requires_different_provider
            )
        if personal_oauth_enabled is not None:
            record.personal_oauth_enabled = personal_oauth_enabled
        if eval_score_imputation is not None:
            record.eval_score_imputation = eval_score_imputation
        if image_capability_filtering is not None:
            record.image_capability_filtering = image_capability_filtering
        if lease_context_enabled is not None:
            record.lease_context_enabled = lease_context_enabled
        if personal_oauth_fallback_enabled is not None:
            record.personal_oauth_fallback_enabled = personal_oauth_fallback_enabled
        now = datetime.now(tz=UTC)
        record.updated_at = now
        if eval_ids is not None:
            await self._replace_router_eval_imports(
                session,
                router_id=record.id,
                organization_id=organization_id,
                eval_ids=normalized_eval_ids,
                created_at=now,
            )
        await session.commit()
        return await self._summary(session, record)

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
        # Serialize with set_default_router so a concurrent promotion of this
        # router does not leave the org with a deleted router as its default.
        await session.execute(
            select(Organization.id)
            .where(Organization.id == organization_id)
            .with_for_update()
        )
        record = await self._get_active_router(session, organization_id, router_id)
        if record.is_default:
            raise ValueError(
                "Choose another default router before deleting this router."
            )
        record.deleted_at = datetime.now(tz=UTC)
        record.updated_at = record.deleted_at
        await session.commit()
        return await self._summary(session, record)

    async def resolve_router(
        self,
        session: AsyncSession,
        *,
        router_id: str,
        plaintext_api_key: str,
        prefix_hashes: list[str] | None = None,
        client_harness: ClientHarness | None = None,
    ) -> ResolvedModelRouter | None:
        if router_id == DEFAULT_ROUTER_ALIAS:
            auth = await self._organization_service.authenticate_api_key(
                session,
                plaintext_key=plaintext_api_key,
                required_key_type=None,
            )
            if auth is None:
                return None
            router = await self._get_default_router(session, auth.organization_id)
            if router is None:
                return None
        else:
            router = await session.get(ModelRouter, router_id)
            if router is None or router.deleted_at is not None:
                return None
            auth = await self._organization_service.authenticate_api_key(
                session,
                plaintext_key=plaintext_api_key,
                required_key_type=API_KEY_TYPE_ROUTING,
                organization_id=router.organization_id,
            )
            if auth is None:
                return None
        return await self._resolved_router(
            session,
            router,
            api_key_id=auth.api_key_id,
            attributed_user_id=auth.credential_user_id,
            credential_user_id=auth.credential_user_id,
            prefix_hashes=prefix_hashes,
            client_harness=client_harness,
        )

    async def resolve_router_for_organization(
        self,
        session: AsyncSession,
        *,
        router_id: str,
        organization_id: str,
        user_id: str | None = None,
        prefix_hashes: list[str] | None = None,
        client_harness: ClientHarness | None = None,
    ) -> ResolvedModelRouter | None:
        if router_id == DEFAULT_ROUTER_ALIAS:
            router = await self._get_default_router(session, organization_id)
        else:
            try:
                router = await self._get_active_router(
                    session, organization_id, router_id
                )
            except OrganizationNotFoundError:
                return None
        if router is None:
            return None
        return await self._resolved_router(
            session,
            router,
            credential_user_id=user_id,
            prefix_hashes=prefix_hashes,
            client_harness=client_harness,
        )

    async def _resolved_router(
        self,
        session: AsyncSession,
        router: ModelRouter,
        *,
        credential_user_id: str | None,
        prefix_hashes: list[str] | None = None,
        client_harness: ClientHarness | None = None,
        api_key_id: str | None = None,
        attributed_user_id: str | None = None,
    ) -> ResolvedModelRouter:
        credentials = await self._provider_credentials(session, router)
        model_settings = await _router_model_settings_for(session, router.id)
        enabled_models = tuple(model for model, _, _ in model_settings)
        model_providers = {model: provider for model, provider, _ in model_settings}
        stored_fast_models = tuple(
            model for model, _, fast_mode in model_settings if fast_mode
        )
        model_configs = await router_model_execution_configs(
            session,
            enabled_models,
            organization_id=router.organization_id,
            model_providers=model_providers,
        )
        routable_models = tuple(
            model for model in enabled_models if model in model_configs
        )
        custom_credentials = await self._custom_provider_credentials(
            organization_id=router.organization_id,
            model_configs=model_configs,
        )
        credentials = credentials | custom_credentials
        if router.personal_oauth_enabled:
            oauth_providers = {
                "openai": SubscriptionOAuthProvider.OPENAI_CODEX,
            }
            if client_harness == "claude_code":
                oauth_providers["anthropic"] = (
                    SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE
                )
            for model_provider, oauth_provider in oauth_providers.items():
                credential = await self._resolve_attributed_user_oauth_credential(
                    credential_user_id=credential_user_id,
                    execution_providers={
                        model_configs[model].provider for model in routable_models
                    },
                    model_provider=model_provider,
                    oauth_provider=oauth_provider,
                    fallback_enabled=router.personal_oauth_fallback_enabled,
                )
                if credential is not None:
                    credentials[model_provider] = credential
        active_credentials = _credentials_for_providers(
            credentials,
            (model_configs[model].provider for model in routable_models),
        )
        _validate_managed_key_sources_supported(active_credentials, model_configs)
        active_credentials = await self._resolve_referenced_provider_credentials(
            session,
            organization_id=router.organization_id,
            credentials=active_credentials,
        )
        model_thinking_levels = _normalize_model_thinking_levels(
            None,
            models=routable_models,
            model_configs=model_configs,
            current=router.model_thinking_levels,
        )
        runtime_model_configs = _model_configs_for_credentials(
            model_configs,
            active_credentials,
        )
        fast_models = _normalize_fast_models(
            None,
            models=routable_models,
            model_configs=runtime_model_configs,
            current=stored_fast_models,
        )
        fast_model_set = set(fast_models)
        output_token_overrides = _normalize_model_output_token_overrides(
            None,
            models=routable_models,
            model_thinking_levels=model_thinking_levels,
            current=router.model_output_token_overrides,
        )
        resolved_model_configs = {
            model_id: replace(
                config,
                fast_mode=model_id in fast_model_set,
                average_output_tokens=_merged_average_output_tokens(
                    config.average_output_tokens,
                    output_token_overrides.get(model_id),
                ),
            )
            for model_id, config in runtime_model_configs.items()
        }
        resolved = ResolvedModelRouter(
            organization_id=router.organization_id,
            api_key_id=api_key_id,
            attributed_user_id=attributed_user_id,
            enabled_models=routable_models,
            provider_keys=_with_subscription_provider_aliases(
                self._resolved_provider_keys(active_credentials),
                active_credentials,
            ),
            provider_auth=self._resolved_provider_auth(active_credentials),
            provider_key_sources=_with_subscription_provider_aliases(
                _provider_key_sources(active_credentials),
                active_credentials,
            ),
            zdr=router.zdr,
            evals=tuple(
                await self._resolved_router_evals(
                    session,
                    router_id=router.id,
                    enabled_models=routable_models,
                    model_configs=model_configs,
                )
            ),
            router_id=router.id,
            prefix_hits=await self._fresh_prefix_hits(
                session,
                router_id=router.id,
                prefix_hashes=prefix_hashes,
                model_configs=model_configs,
            ),
            routing_strategy=router.routing_strategy,
            custom_config=_stored_custom_router_config(
                router.custom_config_json,
                model_configs=model_configs,
            ),
            model_thinking_levels=model_thinking_levels,
            fast_models=fast_models,
            model_prices={
                model_id: (
                    config.fast_mode_cost
                    if model_id in fast_model_set and config.fast_mode_cost is not None
                    else config.cost
                )
                for model_id, config in model_configs.items()
            },
            model_configs=resolved_model_configs,
            speculative_routing=router.speculative_routing,
            primary_retries=router.primary_retries,
            model_fallback_enabled=router.model_fallback_enabled,
            fallback_requires_different_provider=(
                router.fallback_requires_different_provider
            ),
            eval_score_imputation=router.eval_score_imputation,
            image_capability_filtering=router.image_capability_filtering,
            lease_context_enabled=router.lease_context_enabled,
        )
        return resolved

    async def _fresh_prefix_hits(
        self,
        session: AsyncSession,
        *,
        router_id: str,
        prefix_hashes: list[str] | None,
        model_configs: dict[str, RouterModelExecutionConfig],
    ) -> tuple[ResolvedRoutingPrefixHit, ...]:
        """Entries matching the lookup hashes on either hash tier.

        The cutoff is the conversation-identity lookback, not the cache
        warmth window: the runtime downgrades hits older than the warmth
        window to identity-only itself, using each hit's updated_at.
        """
        if not prefix_hashes:
            return ()
        cutoff = datetime.now(tz=UTC) - ROUTING_CONVERSATION_LOOKBACK
        result = await session.execute(
            select(RoutingPrefixEntry).where(
                or_(
                    RoutingPrefixEntry.prefix_hash.in_(prefix_hashes),
                    RoutingPrefixEntry.loose_prefix_hash.in_(prefix_hashes),
                ),
                RoutingPrefixEntry.router_id == router_id,
                RoutingPrefixEntry.updated_at > cutoff,
            )
        )
        return tuple(
            ResolvedRoutingPrefixHit(
                hash=entry.prefix_hash,
                loose_hash=entry.loose_prefix_hash,
                conversation_id=entry.conversation_id,
                model=entry.model,
                provider=entry.provider,
                next_model=entry.next_model,
                next_reasoning_effort=normalize_router_model_thinking_level(
                    entry.next_reasoning_effort,
                    model_id=entry.next_model,
                    model_configs=model_configs,
                ),
                message_depth=entry.message_depth,
                provider_block_depth=entry.provider_block_depth,
                prompt_anchor_depth=entry.prompt_anchor_depth,
                prompt_tokens=entry.prompt_tokens,
                benchmark_replay_depth=entry.benchmark_replay_depth,
                input_tokens=entry.input_tokens,
                cache_read_tokens=entry.cache_read_tokens,
                cache_write_tokens=entry.cache_write_tokens,
                tool_choice_fp=entry.tool_choice_fp,
                response_format_fp=entry.response_format_fp,
                reasoning_bucket=normalize_router_model_thinking_level(
                    entry.reasoning_bucket,
                    model_id=entry.model,
                    model_configs=model_configs,
                ),
                lease_turns_remaining=entry.lease_turns_remaining,
                pending_lease_model=entry.pending_lease_model,
                pending_lease_reasoning_effort=entry.pending_lease_reasoning_effort,
                pending_lease_turns=entry.pending_lease_turns,
                pending_lease_reason=entry.pending_lease_reason,
                pending_lease_output_text=entry.pending_lease_output_text,
                reason=entry.reason,
                updated_at=entry.updated_at,
            )
            for entry in result.scalars()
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

    async def _get_default_router(
        self, session: AsyncSession, organization_id: str
    ) -> ModelRouter | None:
        return await session.scalar(
            select(ModelRouter).where(
                ModelRouter.organization_id == organization_id,
                ModelRouter.is_default.is_(True),
                ModelRouter.deleted_at.is_(None),
            )
        )

    async def set_default_router(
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
        # Serialize switches before reading the current flag so concurrent
        # requests cannot both act on stale default state.
        await session.execute(
            select(Organization.id)
            .where(Organization.id == organization_id)
            .with_for_update()
        )
        record = await self._get_active_router(session, organization_id, router_id)
        if record.is_default:
            await session.commit()
            return await self._summary(session, record)
        now = datetime.now(tz=UTC)
        await session.execute(
            update(ModelRouter)
            .where(
                ModelRouter.organization_id == organization_id,
                ModelRouter.is_default.is_(True),
                ModelRouter.deleted_at.is_(None),
            )
            .values(is_default=False, updated_at=now)
        )
        record.is_default = True
        record.updated_at = now
        await session.commit()
        return await self._summary(session, record)

    async def _summary(
        self, session: AsyncSession, record: ModelRouter
    ) -> ModelRouterSummary:
        credentials = await self._provider_credentials(session, record)
        model_settings = await _router_model_settings_for(session, record.id)
        enabled_models = tuple(model for model, _, _ in model_settings)
        model_providers = {model: provider for model, provider, _ in model_settings}
        stored_fast_models = tuple(
            model for model, _, fast_mode in model_settings if fast_mode
        )
        model_configs = await router_model_execution_configs(
            session,
            enabled_models,
            organization_id=record.organization_id,
            model_providers=model_providers,
        )
        custom_credentials = {
            provider: _StoredProviderCredential(source="user")
            for provider in _custom_provider_credential_ids(model_configs)
        }
        all_credentials = credentials | custom_credentials
        # Summaries render stored state even when credentials have drifted from
        # enabled models; only resolve enforces that every provider has a key.
        active_credentials = {
            provider: all_credentials[provider]
            for provider in sorted(set(model_providers.values()))
            if provider in all_credentials
        }
        model_thinking_levels = _normalize_model_thinking_levels(
            None,
            models=enabled_models,
            model_configs=model_configs,
            current=record.model_thinking_levels,
        )
        model_output_token_overrides = _normalize_model_output_token_overrides(
            None,
            models=enabled_models,
            model_thinking_levels=model_thinking_levels,
            current=record.model_output_token_overrides,
        )
        fast_models = _normalize_fast_models(
            None,
            models=enabled_models,
            model_configs=model_configs,
            current=stored_fast_models,
        )
        return ModelRouterSummary(
            id=record.id,
            name=record.name,
            is_default=record.is_default,
            enabled_models=enabled_models,
            model_providers=model_providers,
            providers=tuple(sorted(active_credentials)),
            provider_key_sources=_provider_key_sources(active_credentials),
            provider_credential_ids=_provider_credential_ids(active_credentials),
            provider_auth=_provider_auth_summaries(active_credentials),
            zdr=record.zdr,
            evals=tuple(await self._router_eval_summaries(session, record.id)),
            created_by_user_id=record.created_by_user_id,
            created_at=record.created_at,
            updated_at=record.updated_at,
            deleted_at=record.deleted_at,
            routing_strategy=record.routing_strategy,
            custom_config=_stored_custom_router_config(
                record.custom_config_json,
                model_configs=model_configs,
            ),
            model_thinking_levels=model_thinking_levels,
            model_output_token_overrides=model_output_token_overrides,
            fast_models=fast_models,
            speculative_routing=record.speculative_routing,
            primary_retries=record.primary_retries,
            model_fallback_enabled=record.model_fallback_enabled,
            fallback_requires_different_provider=(
                record.fallback_requires_different_provider
            ),
            personal_oauth_enabled=record.personal_oauth_enabled,
            personal_oauth_fallback_enabled=record.personal_oauth_fallback_enabled,
            eval_score_imputation=record.eval_score_imputation,
            image_capability_filtering=record.image_capability_filtering,
            lease_context_enabled=record.lease_context_enabled,
        )

    async def _current_router_eval_ids(
        self, session: AsyncSession, router_id: str
    ) -> tuple[str, ...]:
        result = await session.execute(
            select(ModelRouterEvalImport.eval_id)
            .where(ModelRouterEvalImport.router_id == router_id)
            .order_by(ModelRouterEvalImport.row_index.asc())
        )
        return tuple(result.scalars())

    async def _replace_router_eval_imports(
        self,
        session: AsyncSession,
        *,
        router_id: str,
        organization_id: str,
        eval_ids: tuple[str, ...],
        created_at: datetime,
    ) -> None:
        records = await self._visible_eval_records(session, organization_id, eval_ids)
        await session.execute(
            delete(ModelRouterEvalImport).where(
                ModelRouterEvalImport.router_id == router_id
            )
        )
        for index, record in enumerate(records):
            session.add(
                ModelRouterEvalImport(
                    router_id=router_id,
                    eval_id=record.id,
                    row_index=index,
                    created_at=created_at,
                )
            )

    async def _visible_eval_records(
        self, session: AsyncSession, organization_id: str, eval_ids: tuple[str, ...]
    ) -> list[Eval]:
        if not eval_ids:
            return []
        result = await session.execute(
            select(Eval).where(
                Eval.id.in_(eval_ids),
                Eval.deleted_at.is_(None),
                or_(
                    Eval.organization_id.is_(None),
                    Eval.organization_id == organization_id,
                ),
            )
        )
        records_by_id = {record.id: record for record in result.scalars()}
        for eval_id in eval_ids:
            if eval_id not in records_by_id:
                raise EvalNotFoundError(f"Unknown eval {eval_id!r}.")
        return [records_by_id[eval_id] for eval_id in eval_ids]

    async def _router_eval_summaries(
        self, session: AsyncSession, router_id: str
    ) -> list[ModelRouterEvalSummary]:
        result = await session.execute(
            select(ModelRouterEvalImport, Eval)
            .join(Eval, Eval.id == ModelRouterEvalImport.eval_id)
            .where(
                ModelRouterEvalImport.router_id == router_id,
                Eval.deleted_at.is_(None),
            )
            .order_by(ModelRouterEvalImport.row_index.asc(), Eval.id.asc())
        )
        summaries: list[ModelRouterEvalSummary] = []
        for _import_record, eval_record in result.all():
            summaries.append(
                ModelRouterEvalSummary(
                    id=eval_record.id,
                    name=eval_record.name,
                    description=eval_record.description,
                    min_score=eval_record.min_score,
                    max_score=eval_record.max_score,
                    row_count=await self._eval_score_count(session, eval_record.id),
                )
            )
        return summaries

    async def _resolved_router_evals(
        self,
        session: AsyncSession,
        *,
        router_id: str,
        enabled_models: tuple[str, ...],
        model_configs: dict[str, RouterModelExecutionConfig],
    ) -> list[ResolvedRouterEval]:
        result = await session.execute(
            select(ModelRouterEvalImport, Eval)
            .join(Eval, Eval.id == ModelRouterEvalImport.eval_id)
            .where(
                ModelRouterEvalImport.router_id == router_id,
                Eval.deleted_at.is_(None),
            )
            .order_by(ModelRouterEvalImport.row_index.asc(), Eval.id.asc())
        )
        imported_evals = result.all()
        scores_by_eval = await visible_eval_scores_by_eval(
            session,
            [eval_record.id for _import_record, eval_record in imported_evals],
            model_ids=enabled_models,
        )
        evals: list[ResolvedRouterEval] = []
        for _import_record, eval_record in imported_evals:
            evals.append(
                ResolvedRouterEval(
                    id=eval_record.id,
                    name=eval_record.name,
                    description=eval_record.description,
                    min_score=eval_record.min_score,
                    max_score=eval_record.max_score,
                    scores=tuple(
                        self._resolved_eval_scores(
                            scores_by_eval[eval_record.id],
                            enabled_models,
                            model_configs,
                        )
                    ),
                )
            )
        return evals

    def _resolved_eval_scores(
        self,
        scores: Sequence[EvalScore],
        enabled_models: tuple[str, ...],
        model_configs: dict[str, RouterModelExecutionConfig],
    ) -> list[ResolvedRouterEvalScore]:
        resolved: dict[
            tuple[str, str | None],
            tuple[tuple[int, int], ResolvedRouterEvalScore],
        ] = {}
        enabled_model_set = set(enabled_models)
        for score in scores:
            if score.model_id not in enabled_model_set:
                continue
            source_level = _eval_score_thinking_level(score.metadata_json)
            thinking_level = normalize_router_model_thinking_level(
                source_level,
                model_id=score.model_id,
                model_configs=model_configs,
            )
            key = (score.model_id, thinking_level)
            rank = router_model_thinking_level_alias_rank(
                source_level,
                normalized_level=thinking_level,
            )
            existing = resolved.get(key)
            if existing is not None and existing[0] <= rank:
                continue
            resolved[key] = (
                rank,
                ResolvedRouterEvalScore(
                    model_id=score.model_id,
                    score=score.score,
                    notes=score.notes,
                    thinking_level=thinking_level,
                ),
            )
        return [score for _, score in resolved.values()]

    async def _eval_score_count(self, session: AsyncSession, eval_id: str) -> int:
        return await visible_eval_score_count(session, eval_id)

    async def _provider_credentials(
        self,
        session: AsyncSession,
        record: ModelRouter,
    ) -> dict[str, _StoredProviderCredential]:
        binding_rows = (
            await session.execute(
                select(
                    ModelRouterProviderCredentialBinding,
                    OrganizationCredential,
                )
                .outerjoin(
                    OrganizationCredential,
                    and_(
                        OrganizationCredential.id
                        == ModelRouterProviderCredentialBinding.credential_id,
                        OrganizationCredential.scope == "organization",
                        OrganizationCredential.organization_id
                        == record.organization_id,
                    ),
                )
                .where(ModelRouterProviderCredentialBinding.router_id == record.id)
                .order_by(ModelRouterProviderCredentialBinding.provider)
            )
        ).all()
        if binding_rows:
            credentials: dict[str, _StoredProviderCredential] = {}
            for binding, credential in binding_rows:
                if binding.source == "managed":
                    credentials[binding.provider] = _StoredProviderCredential(
                        source="managed"
                    )
                    continue
                if credential is None or credential.deleted_at is not None:
                    raise ValueError(
                        f"Selected credential for {provider_label(binding.provider)} is unavailable."
                    )
                credentials[binding.provider] = await self._stored_provider_credential(
                    credential,
                )
            return credentials

        if record.provider_keys_ciphertext is None:
            return {
                provider: _StoredProviderCredential(source="managed")
                for provider in record.provider_names
            }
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

    async def _stored_provider_credential(
        self,
        record: OrganizationCredential,
    ) -> _StoredProviderCredential:
        if record.credential_kind != "secret":
            raise ValueError(f"Credential {record.name} is not a provider secret.")
        if record.auth_scheme != "aws_sigv4":
            return _StoredProviderCredential(
                source="user",
                credential_id=record.id,
            )
        plaintext = await self._cipher.decrypt(
            record.ciphertext,
            key_name=record.kms_key_name,
        )
        return _StoredProviderCredential(
            source="user",
            credential_id=record.id,
            aws_sigv4=_parse_aws_sigv4_credential_payload(plaintext),
        )

    async def _replace_provider_credential_bindings(
        self,
        session: AsyncSession,
        *,
        record: ModelRouter,
        credentials: dict[str, _StoredProviderCredential],
        user_id: str,
    ) -> dict[str, _StoredProviderCredential]:
        """Persist references only, translating legacy inline inputs atomically."""
        await session.execute(
            delete(ModelRouterProviderCredentialBinding).where(
                ModelRouterProviderCredentialBinding.router_id == record.id
            )
        )
        now = datetime.now(tz=UTC)
        stored: dict[str, _StoredProviderCredential] = {}
        for provider, credential in sorted(credentials.items()):
            if credential.source == "managed":
                session.add(
                    ModelRouterProviderCredentialBinding(
                        router_id=record.id,
                        provider=provider,
                        source="managed",
                        credential_id=None,
                        created_at=now,
                        updated_at=now,
                    )
                )
                stored[provider] = credential
                continue

            credential_id = credential.credential_id
            if credential_id is None:
                persisted = await self._upsert_migrated_router_credential(
                    session,
                    record=record,
                    provider=provider,
                    credential=credential,
                    user_id=user_id,
                    now=now,
                )
                credential_id = persisted.id
            session.add(
                ModelRouterProviderCredentialBinding(
                    router_id=record.id,
                    provider=provider,
                    source="credential",
                    credential_id=credential_id,
                    created_at=now,
                    updated_at=now,
                )
            )
            stored[provider] = _StoredProviderCredential(
                source="user",
                credential_id=credential_id,
                aws_sigv4=credential.aws_sigv4,
            )
        await session.flush()
        return stored

    async def _upsert_migrated_router_credential(
        self,
        session: AsyncSession,
        *,
        record: ModelRouter,
        provider: str,
        credential: _StoredProviderCredential,
        user_id: str,
        now: datetime,
    ) -> OrganizationCredential:
        migration_key = f"router:{record.id}:provider:{provider}"
        persisted = await session.scalar(
            select(OrganizationCredential).where(
                OrganizationCredential.migration_key == migration_key
            )
        )
        if credential.aws_sigv4 is not None:
            plaintext = _serialize_aws_sigv4_credential_payload(credential.aws_sigv4)
            auth_scheme = "aws_sigv4"
            safe_metadata = {"region": credential.aws_sigv4.region}
        elif credential.key is not None:
            plaintext = credential.key
            auth_scheme = "api_key"
            safe_metadata = {}
        else:
            raise ValueError(
                f"Provider credential for {provider_label(provider)} is missing."
            )
        ciphertext = await self._cipher.encrypt(plaintext)
        if persisted is None:
            persisted = OrganizationCredential(
                id=generate_prefixed_id("cred"),
                organization_id=record.organization_id,
                owner_user_id=None,
                scope="organization",
                name=_migrated_router_credential_name(record.id, provider),
                label=f"{record.name} · {provider_label(provider)}",
                provider=provider,
                auth_scheme=auth_scheme,
                safe_metadata=safe_metadata,
                payload_version=1,
                migration_key=migration_key,
                credential_kind="secret",
                oauth_provider=None,
                ciphertext=ciphertext,
                kms_key_name=self._cipher.key_name,
                value_fingerprint=hashlib.sha256(plaintext.encode("utf-8")).hexdigest(),
                created_by_user_id=user_id,
                updated_by_user_id=user_id,
                created_at=now,
                updated_at=now,
                last_used_at=None,
                deleted_at=None,
            )
            session.add(persisted)
        else:
            persisted.label = f"{record.name} · {provider_label(provider)}"
            persisted.provider = provider
            persisted.auth_scheme = auth_scheme
            persisted.safe_metadata = safe_metadata
            persisted.payload_version = 1
            persisted.credential_kind = "secret"
            persisted.oauth_provider = None
            persisted.ciphertext = ciphertext
            persisted.kms_key_name = self._cipher.key_name
            persisted.value_fingerprint = hashlib.sha256(
                plaintext.encode("utf-8")
            ).hexdigest()
            persisted.updated_by_user_id = user_id
            persisted.updated_at = now
            persisted.deleted_at = None
        await session.flush()
        return persisted

    def _build_provider_credentials(
        self,
        providers: tuple[str, ...],
        provider_keys: dict[str, object],
        provider_key_sources: dict[str, object] | None,
        *,
        provider_credential_updates: dict[str, _StoredProviderCredential],
        managed_key_support: dict[str, bool],
        custom_key_providers: set[str],
        current_credentials: dict[str, _StoredProviderCredential] | None,
    ) -> dict[str, _StoredProviderCredential]:
        provider_key_updates = _normalize_provider_key_updates(provider_keys)
        source_updates = _normalize_provider_key_sources(provider_key_sources)
        required_providers = set(providers) - custom_key_providers
        if (
            required_providers
            and current_credentials is None
            and not provider_key_updates
            and not provider_credential_updates
            and not source_updates
        ):
            raise ValueError("At least one provider key is required.")

        custom_source_updates = set(source_updates) & custom_key_providers
        for provider in sorted(custom_source_updates):
            if source_updates[provider] != "user":
                raise ValueError(
                    f"Dari-managed {provider_label(provider)} provider keys are not available for custom models."
                )
        custom_key_updates = set(provider_key_updates) & custom_key_providers
        if custom_key_updates:
            provider = sorted(custom_key_updates)[0]
            raise ValueError(
                f"Provider key for {provider_label(provider)} is configured by the custom model credential."
            )
        custom_credential_updates = (
            set(provider_credential_updates) & custom_key_providers
        )
        if custom_credential_updates:
            provider = sorted(custom_credential_updates)[0]
            raise ValueError(
                f"Provider credential for {provider_label(provider)} is configured by the custom model credential."
            )

        unused_providers = (
            (
                set(provider_key_updates)
                | set(provider_credential_updates)
                | set(source_updates)
            )
            - required_providers
            - custom_source_updates
        )
        if unused_providers:
            provider = sorted(unused_providers)[0]
            raise ValueError(
                f"Provider credentials for {provider_label(provider)} do not match any enabled model."
            )

        current = current_credentials or {}
        credentials: dict[str, _StoredProviderCredential] = {}
        for provider in sorted(required_providers):
            credentials[provider] = self._credential_from_input(
                provider,
                key_update=provider_key_updates.get(provider),
                credential_update=provider_credential_updates.get(provider),
                source_update=source_updates.get(provider),
                managed_key_supported=managed_key_support.get(provider, False),
                current=current.get(provider),
            )
        return credentials

    def _credential_from_input(
        self,
        provider: str,
        *,
        key_update: str | None,
        credential_update: _StoredProviderCredential | None,
        source_update: ProviderKeySource | None,
        managed_key_supported: bool,
        current: _StoredProviderCredential | None,
    ) -> _StoredProviderCredential:
        source = _selected_provider_key_source(
            key_update=key_update,
            credential_update=credential_update,
            source_update=source_update,
            current=current,
        )
        if source == "managed":
            if not managed_key_supported:
                raise ValueError(
                    f"Dari-managed {provider_label(provider)} provider keys are not available for one or more enabled models."
                )
            if key_update is not None or credential_update is not None:
                raise ValueError(
                    f"Provider credential for {provider_label(provider)} must be omitted "
                    "when using a Dari-managed key source."
                )
            if current is None or current.source != "managed":
                self._require_managed_provider_key(provider)
            return _StoredProviderCredential(source="managed")
        if credential_update is not None and credential_update.aws_sigv4 is not None:
            if provider != "amazon-bedrock":
                raise ValueError(
                    f"Structured provider authentication is not supported for {provider_label(provider)}."
                )
            return _StoredProviderCredential(
                source="user",
                credential_id=credential_update.credential_id,
                aws_sigv4=credential_update.aws_sigv4,
            )
        if key_update is not None:
            return _StoredProviderCredential(source="user", key=key_update)
        if credential_update is not None:
            return credential_update
        if (
            current is not None
            and current.source == "user"
            and (
                current.key is not None
                or current.credential_id is not None
                or current.aws_sigv4 is not None
            )
        ):
            return current
        raise ValueError(
            f"Provider key for {provider_label(provider)} is required by the enabled models."
        )

    async def _resolve_attributed_user_oauth_credential(
        self,
        *,
        credential_user_id: str | None,
        execution_providers: set[str],
        model_provider: str,
        oauth_provider: SubscriptionOAuthProvider,
        fallback_enabled: bool,
    ) -> _StoredProviderCredential | None:
        if model_provider not in execution_providers:
            return None
        provider_name = provider_label(model_provider)
        if credential_user_id is None:
            if fallback_enabled:
                return None
            raise PersonalSubscriptionUnavailableError(
                f"This router requires a personal {provider_name} subscription, "
                "but this request is not attributed to a user. Attribute the API key "
                "to a user or enable the router credential fallback."
            )
        if self._organization_credential_resolver is None:
            raise RuntimeError(
                "Organization credential resolution is not configured for routers."
            )

        try:
            stored = await self._organization_credential_resolver.resolve_user_oauth(
                credential_user_id,
                oauth_provider,
            )
            if (
                stored.credential_scope != "user"
                or stored.owner_user_id != credential_user_id
                or stored.oauth_provider != oauth_provider
                or not stored.value.strip()
            ):
                raise ValueError(
                    f"The user's {provider_name} subscription credential is invalid."
                )
        except (OrganizationCredentialNotFoundError, RuntimeError, ValueError) as exc:
            if fallback_enabled:
                return None
            raise PersonalSubscriptionUnavailableError(
                f"Your {provider_name} subscription is unavailable, and this router's "
                "credential fallback is disabled. Reconnect it at "
                "https://app.dari.dev/credentials, or enable the router credential fallback."
            ) from exc

        return _StoredProviderCredential(
            source="subscription",
            key=stored.value.strip(),
            oauth_provider=oauth_provider,
        )

    async def _custom_provider_credentials(
        self,
        *,
        organization_id: str,
        model_configs: dict[str, RouterModelExecutionConfig],
    ) -> dict[str, _StoredProviderCredential]:
        credential_ids = _custom_provider_credential_ids(model_configs)
        if not credential_ids:
            return {}
        if self._organization_credential_resolver is None:
            raise RuntimeError(
                "Organization credential resolution is not configured for routers."
            )

        credentials: dict[str, _StoredProviderCredential] = {}
        for provider, credential_id in credential_ids.items():
            try:
                stored = await self._organization_credential_resolver.resolve_by_id(
                    organization_id,
                    credential_id,
                )
            except OrganizationCredentialNotFoundError as exc:
                raise ValueError(
                    f"Custom provider {provider_label(provider)} credential is missing."
                ) from exc
            _validate_organization_credential_provider(
                provider,
                credential_name=stored.name,
                credential_kind=stored.credential_kind,
                credential_provider=stored.provider,
                auth_scheme=stored.auth_scheme,
            )
            credentials[provider] = _resolved_organization_provider_credential(
                stored,
                credential_id=credential_id,
            )
        return credentials

    async def _selected_organization_provider_credentials(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
        provider_credential_ids: dict[str, object] | None,
    ) -> dict[str, _StoredProviderCredential]:
        selected = _normalize_provider_credential_ids(provider_credential_ids)
        if not selected:
            return {}

        records = await session.scalars(
            select(OrganizationCredential).where(
                OrganizationCredential.organization_id == organization_id,
                OrganizationCredential.id.in_(set(selected.values())),
                OrganizationCredential.deleted_at.is_(None),
            )
        )
        records_by_id = {record.id: record for record in records}
        provider_credentials: dict[str, _StoredProviderCredential] = {}
        for provider, credential_id in selected.items():
            record = records_by_id.get(credential_id)
            if record is None:
                raise ValueError(
                    f"Selected credential for {provider_label(provider)} is unavailable."
                )
            _validate_organization_credential_provider(
                provider,
                credential_name=record.name,
                credential_kind=record.credential_kind,
                credential_provider=record.provider,
                auth_scheme=record.auth_scheme,
            )
            provider_credentials[provider] = await self._stored_provider_credential(
                record
            )
        return provider_credentials

    async def _provider_credential_updates(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
        provider_keys: dict[str, object],
        provider_credential_ids: dict[str, object] | None,
        provider_auth: dict[str, object] | None,
    ) -> tuple[dict[str, str], dict[str, _StoredProviderCredential]]:
        direct_provider_keys = _normalize_provider_key_updates(provider_keys)
        selected_provider_credentials = (
            await self._selected_organization_provider_credentials(
                session,
                organization_id=organization_id,
                provider_credential_ids=provider_credential_ids,
            )
        )
        structured_provider_credentials = _normalize_provider_auth_updates(
            provider_auth
        )
        credential_providers = set(selected_provider_credentials)
        auth_providers = set(structured_provider_credentials)
        key_credential_duplicates = credential_providers & set(direct_provider_keys)
        if key_credential_duplicates:
            provider = sorted(key_credential_duplicates)[0]
            raise ValueError(
                f"Choose an existing credential or enter a new key for {provider_label(provider)}, not both."
            )
        auth_duplicates = auth_providers & (
            set(direct_provider_keys) | credential_providers
        )
        if auth_duplicates:
            provider = sorted(auth_duplicates)[0]
            raise ValueError(
                f"Choose exactly one credential method for {provider_label(provider)}."
            )
        return (
            direct_provider_keys,
            selected_provider_credentials | structured_provider_credentials,
        )

    async def _resolve_referenced_provider_credentials(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
        credentials: dict[str, _StoredProviderCredential],
    ) -> dict[str, _StoredProviderCredential]:
        resolved: dict[str, _StoredProviderCredential] = {}
        for provider, credential in credentials.items():
            if credential.credential_id is None:
                resolved[provider] = credential
                continue
            if self._organization_credential_resolver is None:
                record = await session.scalar(
                    select(OrganizationCredential).where(
                        OrganizationCredential.scope == "organization",
                        OrganizationCredential.organization_id == organization_id,
                        OrganizationCredential.id == credential.credential_id,
                        OrganizationCredential.deleted_at.is_(None),
                    )
                )
                if record is None:
                    raise ValueError(
                        f"Selected credential for {provider_label(provider)} is unavailable."
                    )
                plaintext = await self._cipher.decrypt(
                    record.ciphertext,
                    key_name=record.kms_key_name,
                )
                record.last_used_at = datetime.now(tz=UTC)
                stored = ResolvedOrganizationCredential(
                    name=record.name,
                    value=plaintext,
                    provider=record.provider,
                    auth_scheme=record.auth_scheme,
                    credential_kind=record.credential_kind,
                    credential_scope="organization",
                    oauth_provider=(
                        SubscriptionOAuthProvider(record.oauth_provider)
                        if record.oauth_provider is not None
                        else None
                    ),
                )
            else:
                stored = await self._organization_credential_resolver.resolve_by_id(
                    organization_id,
                    credential.credential_id,
                )
            _validate_organization_credential_provider(
                provider,
                credential_name=stored.name,
                credential_kind=stored.credential_kind,
                credential_provider=stored.provider,
                auth_scheme=stored.auth_scheme,
            )
            resolved[provider] = _resolved_organization_provider_credential(
                stored,
                credential_id=credential.credential_id,
            )
        return resolved

    def _resolved_provider_keys(
        self, credentials: dict[str, _StoredProviderCredential]
    ) -> dict[str, str]:
        return {
            provider: self._resolved_provider_key(provider, credential)
            for provider, credential in credentials.items()
            if credential.aws_sigv4 is None
        }

    def _resolved_provider_auth(
        self, credentials: dict[str, _StoredProviderCredential]
    ) -> dict[str, dict[str, str | None]]:
        return {
            provider: {
                "type": "aws_sigv4",
                "access_key_id": credential.aws_sigv4.access_key_id,
                "secret_access_key": credential.aws_sigv4.secret_access_key,
                "session_token": credential.aws_sigv4.session_token,
                "region": credential.aws_sigv4.region,
            }
            for provider, credential in credentials.items()
            if credential.aws_sigv4 is not None
        }

    def _resolved_provider_key(
        self, provider: str, credential: _StoredProviderCredential
    ) -> str:
        # Managed keys are resolved from configuration; every other source
        # (the org's own key, or a personal subscription token) carries its own.
        if credential.source != "managed":
            if credential.key is None:
                raise ValueError(
                    f"Stored router provider key for {provider_label(provider)} is missing."
                )
            return credential.key
        managed_key = self._managed_provider_key(provider)
        if managed_key is None:
            raise ValueError(
                f"Dari-managed {provider_label(provider)} provider key is not configured."
            )
        return managed_key

    def _require_managed_provider_key(self, provider: str) -> str:
        managed_key = self._managed_provider_key(provider)
        if managed_key is None:
            raise ValueError(
                f"Dari-managed {provider_label(provider)} provider key is not configured."
            )
        return managed_key

    def _managed_provider_key(self, provider: str) -> str | None:
        if self._managed_key_resolver is None:
            return None
        managed_credential = managed_llm_credential_for_provider(provider)
        if managed_credential is None:
            return None
        value = self._managed_key_resolver.managed_key_for(managed_credential.name)
        if not isinstance(value, str) or not value.strip():
            return None
        return value.strip()


def _validate_request_limit(value: int) -> int:
    if value < 1:
        raise ValueError("Request page limit must be at least 1.")
    if value > ROUTER_REQUESTS_MAX_LIMIT:
        raise ValueError(
            f"Request page limit must be at most {ROUTER_REQUESTS_MAX_LIMIT}."
        )
    return value


def _validate_request_offset(value: int) -> int:
    if value < 0:
        raise ValueError("Request page offset must be non-negative.")
    return value


async def _prepend_chunk(
    first: bytes | None, rest: AsyncIterator[bytes]
) -> AsyncIterator[bytes]:
    if first is not None:
        yield first
    async for chunk in rest:
        yield chunk


def _router_request_summary(
    record: RoutingRequest,
) -> RouterRequestSummary:
    decision_details = _json_object(record.decision_details)
    return RouterRequestSummary(
        id=record.id,
        request_id=record.request_id,
        client_request_id=record.client_request_id,
        api_key_id=record.api_key_id,
        attributed_user_id=record.attributed_user_id,
        routing_strategy=_request_routing_strategy(decision_details),
        prefix_match_depth=record.prefix_match_depth,
        prefix_warm_tokens=record.prefix_warm_tokens,
        stream=record.stream,
        zdr=record.zdr,
        status=record.status,
        error_code=record.error_code,
        error_message=record.error_message,
        message_count=record.message_count,
        has_tools=record.has_tools,
        request_metadata=_request_metadata(record),
        selected_model=record.selected_model,
        selected_reasoning_effort=_coerce_reasoning_effort(
            decision_details.get("selected_reasoning_effort")
        ),
        selected_provider=record.selected_provider,
        provider_key_source=record.provider_key_source,
        selector=_selector_summary(record),
        decision_details=decision_details,
        provider=_provider_summary(record),
        stored_content=RouterRequestStoredContentSummary(
            client_request=record.request_blob_key is not None,
            client_response=record.response_blob_key is not None,
            selector_prompt=record.selector_prompt_blob_key is not None,
            selector_output=record.selector_output_blob_key is not None,
        ),
        client_request_format=routing_request_blob_format(record),
        selector_latency_ms=record.selector_latency_ms,
        provider_latency_ms=record.provider_latency_ms,
        total_latency_ms=record.total_latency_ms,
        received_at=record.received_at,
        completed_at=record.completed_at,
        created_at=record.created_at,
    )


def _selector_summary(
    record: RoutingRequest,
) -> RouterRequestSelectorSummary | None:
    usage = _selector_usage_summary(record)
    reason = record.selector_reason
    if (
        record.selector_model is None
        and record.selector_candidate_models is None
        and record.selector_evals is None
        and record.selector_cost_estimates is None
        and record.selector_previous_model is None
        and reason is None
        and usage is None
    ):
        return None
    return RouterRequestSelectorSummary(
        model=record.selector_model,
        candidate_models=record.selector_candidate_models,
        evals=record.selector_evals,
        cost_estimates=record.selector_cost_estimates,
        previous_model=record.selector_previous_model,
        reason=reason,
        usage=usage,
    )


def _provider_summary(record: RoutingRequest) -> RouterRequestProviderSummary | None:
    usage = _provider_usage_summary(record)
    if record.provider_stop_reason is None and usage is None:
        return None
    return RouterRequestProviderSummary(
        stop_reason=record.provider_stop_reason,
        usage=usage,
    )


def _selector_usage_summary(record: RoutingRequest) -> RouterRequestUsageSummary | None:
    if (
        record.selector_input_tokens is None
        and record.selector_cache_read_tokens is None
        and record.selector_cache_write_tokens is None
        and record.selector_output_tokens is None
        and record.selector_total_cost_usd is None
        and record.selector_pricing_known is None
    ):
        return None
    return RouterRequestUsageSummary(
        input_tokens=record.selector_input_tokens,
        cache_read_tokens=record.selector_cache_read_tokens,
        cache_write_tokens=record.selector_cache_write_tokens,
        output_tokens=record.selector_output_tokens,
        total_tokens=None,
        input_cost_usd=_cost_text(record.selector_input_cost_usd),
        cache_read_cost_usd=_cost_text(record.selector_cache_read_cost_usd),
        cache_write_cost_usd=_cost_text(record.selector_cache_write_cost_usd),
        output_cost_usd=_cost_text(record.selector_output_cost_usd),
        total_cost_usd=_cost_text(record.selector_total_cost_usd),
        pricing_known=record.selector_pricing_known,
    )


def _provider_usage_summary(record: RoutingRequest) -> RouterRequestUsageSummary | None:
    if (
        record.provider_input_tokens is None
        and record.provider_cache_read_tokens is None
        and record.provider_cache_write_tokens is None
        and record.provider_output_tokens is None
        and record.provider_total_tokens is None
        and record.provider_total_cost_usd is None
        and record.provider_pricing_known is None
    ):
        return None
    return RouterRequestUsageSummary(
        input_tokens=record.provider_input_tokens,
        cache_read_tokens=record.provider_cache_read_tokens,
        cache_write_tokens=record.provider_cache_write_tokens,
        output_tokens=record.provider_output_tokens,
        total_tokens=record.provider_total_tokens,
        input_cost_usd=_cost_text(record.provider_input_cost_usd),
        cache_read_cost_usd=_cost_text(record.provider_cache_read_cost_usd),
        cache_write_cost_usd=_cost_text(record.provider_cache_write_cost_usd),
        output_cost_usd=_cost_text(record.provider_output_cost_usd),
        total_cost_usd=_cost_text(record.provider_total_cost_usd),
        pricing_known=record.provider_pricing_known,
    )


def _json_object(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _request_metadata(record: RoutingRequest) -> dict[str, Any]:
    metadata = _json_object(record.request_metadata)
    return {key: value for key, value in metadata.items() if key != "message_roles"}


def _request_routing_strategy(decision_details: dict[str, Any]) -> str:
    strategy = decision_details.get("strategy")
    if isinstance(strategy, str) and strategy in SUPPORTED_ROUTING_STRATEGIES:
        return strategy
    return ROUTING_STRATEGY_SLM


def _coerce_reasoning_effort(value: object) -> ReasoningEffort | None:
    if value is None:
        return None
    if isinstance(value, str) and value in REASONING_EFFORT_VALUES:
        return value
    return None


def _cost_text(value: object) -> str | None:
    return None if value is None else str(value)


def _normalize_model_thinking_levels(
    value: object,
    *,
    models: tuple[str, ...],
    model_configs: dict[str, RouterModelExecutionConfig],
    current: object = None,
) -> dict[str, list[str]]:
    explicit = value is not None
    source = value if explicit else current
    if source is not None and not isinstance(source, dict):
        raise ValueError("Model thinking levels must be an object keyed by model ID.")
    configured = source if isinstance(source, dict) else {}
    if explicit and set(configured) != set(models):
        raise ValueError(
            "Model thinking levels must contain exactly the router's enabled models."
        )

    normalized: dict[str, list[str]] = {}
    for model in models:
        config = model_configs.get(model)
        supported = config.supported_thinking_levels if config is not None else None
        if model in configured:
            raw_levels = configured[model]
        else:
            raw_levels = (
                list(supported)
                if supported is not None
                else list(REASONING_EFFORT_VALUES)
            )
        if not isinstance(raw_levels, list):
            raise ValueError(f"Thinking levels for model {model!r} must be a list.")

        levels: set[str] = set()
        stale_levels: set[str] = set()
        for raw_level in raw_levels:
            if not isinstance(raw_level, str):
                raise ValueError(
                    f"Thinking levels for model {model!r} must be strings."
                )
            level = raw_level.strip().lower()
            if level not in REASONING_EFFORT_VALUES:
                supported_values = ", ".join(REASONING_EFFORT_VALUES)
                raise ValueError(
                    f"Thinking level {raw_level!r} for model {model!r} must be one of: "
                    f"{supported_values}."
                )
            if supported is not None and level not in supported:
                alias = normalize_router_model_thinking_level(
                    level,
                    model_id=model,
                    model_configs=model_configs,
                )
                if not explicit and alias != level:
                    levels.add(alias)
                    continue
                if explicit:
                    raise ValueError(
                        f"Thinking level {level!r} is not supported by router model "
                        f"{model!r}."
                    )
                stale_levels.add(level)
                continue
            levels.add(level)
        if not levels and stale_levels and supported:
            effort_positions = {
                effort: index for index, effort in enumerate(REASONING_EFFORT_VALUES)
            }
            for stale_level in stale_levels:
                nearest_supported = min(
                    supported,
                    key=lambda candidate: (
                        abs(
                            effort_positions[candidate] - effort_positions[stale_level]
                        ),
                        effort_positions[candidate],
                    ),
                )
                levels.add(nearest_supported)
        if not levels:
            raise ValueError(
                f"Router model {model!r} must enable at least one thinking level."
            )
        normalized[model] = [
            level for level in REASONING_EFFORT_VALUES if level in levels
        ]
    return normalized


# Six digits: far above any real per-step output volume, small enough that
# projections stay sane.
ROUTER_OUTPUT_TOKEN_OVERRIDE_MAX = 999_999


def _normalize_model_output_token_overrides(
    value: object,
    *,
    models: tuple[str, ...],
    model_thinking_levels: dict[str, list[str]],
    current: object = None,
) -> dict[str, dict[str, int]]:
    """Per-router expected-output-token overrides, keyed by model then level.

    Overrides are sparse: absent models and levels fall back to catalog
    metadata at resolve time. Explicit payloads validate strictly; stored
    state replays leniently — stale or malformed entries drop instead of
    failing the router, so a bad row can never break summary or resolve.
    """
    explicit = value is not None
    source = value if explicit else current
    if explicit and not isinstance(source, dict):
        raise ValueError("Output token overrides must be an object keyed by model ID.")
    configured = source if isinstance(source, dict) else {}

    enabled_models = set(models)
    normalized: dict[str, dict[str, int]] = {}
    for raw_model, raw_levels in configured.items():
        if not isinstance(raw_model, str):
            if explicit:
                raise ValueError("Output token override keys must be model ID strings.")
            continue
        if raw_model not in enabled_models:
            if explicit:
                raise ValueError(
                    f"Output token overrides may only contain the router's enabled "
                    f"models; {raw_model!r} is not enabled."
                )
            continue
        if not isinstance(raw_levels, dict):
            if explicit:
                raise ValueError(
                    f"Output token overrides for model {raw_model!r} must be an "
                    f"object keyed by thinking level."
                )
            continue
        enabled_levels = set(model_thinking_levels.get(raw_model, []))
        levels: dict[str, int] = {}
        for raw_level, raw_tokens in raw_levels.items():
            if not isinstance(raw_level, str):
                if explicit:
                    raise ValueError(
                        f"Output token override levels for model {raw_model!r} "
                        f"must be strings."
                    )
                continue
            level = raw_level.strip().lower()
            if level not in REASONING_EFFORT_VALUES:
                if explicit:
                    supported_values = ", ".join(REASONING_EFFORT_VALUES)
                    raise ValueError(
                        f"Output token override level {raw_level!r} for model "
                        f"{raw_model!r} must be one of: {supported_values}."
                    )
                continue
            if level not in enabled_levels:
                if explicit:
                    raise ValueError(
                        f"Output token override level {level!r} is not an enabled "
                        f"thinking level for router model {raw_model!r}."
                    )
                continue
            if (
                isinstance(raw_tokens, bool)
                or not isinstance(raw_tokens, int)
                or raw_tokens <= 0
                or raw_tokens > ROUTER_OUTPUT_TOKEN_OVERRIDE_MAX
            ):
                if explicit:
                    raise ValueError(
                        f"Output token override for model {raw_model!r} level "
                        f"{level!r} must be a positive integer at most "
                        f"{ROUTER_OUTPUT_TOKEN_OVERRIDE_MAX}."
                    )
                continue
            if level in levels:
                if explicit:
                    raise ValueError(
                        f"Output token overrides for model {raw_model!r} contain "
                        f"duplicate thinking level {level!r}."
                    )
                continue
            levels[level] = raw_tokens
        if levels:
            normalized[raw_model] = {
                level: levels[level]
                for level in REASONING_EFFORT_VALUES
                if level in levels
            }
    return normalized


def _merged_average_output_tokens(
    catalog: dict[str, int] | None,
    overrides: dict[str, int] | None,
) -> dict[str, int] | None:
    """Overlay router overrides on catalog per-level averages.

    Custom models may have no catalog averages at all; an override alone then
    enables fixed-turn cost projection for the overridden levels.
    """
    if not overrides:
        return catalog
    merged = dict(catalog or {})
    merged.update(overrides)
    return merged


def _stored_custom_router_config(
    value: dict[str, Any] | None,
    *,
    model_configs: dict[str, RouterModelExecutionConfig],
) -> CustomRouterConfig | None:
    config = CustomRouterConfig.from_storage(value)
    if config is None:
        return None

    def aliased_level(model: str, level: str | None) -> str | None:
        return normalize_router_model_thinking_level(
            level,
            model_id=model,
            model_configs=model_configs,
        )

    return replace(
        config,
        rules=tuple(
            replace(
                rule,
                thinking_level=aliased_level(rule.use, rule.thinking_level),
            )
            for rule in config.rules
        ),
        default_thinking_level=(
            aliased_level(config.default, config.default_thinking_level)
            if config.default is not None
            else None
        ),
    )


def _normalize_fast_models(
    value: object,
    *,
    models: tuple[str, ...],
    model_configs: dict[str, RouterModelExecutionConfig],
    current: object = None,
) -> tuple[str, ...]:
    explicit = value is not None
    source = value if explicit else current
    if source is None:
        return ()
    if explicit and not isinstance(source, list):
        raise ValueError("Fast models must be a list of model IDs.")
    if not explicit and not isinstance(source, (list, tuple)):
        raise ValueError("Fast models must be a list of model IDs.")

    selected: set[str] = set()
    enabled = set(models)
    for raw_model in source:
        if not isinstance(raw_model, str) or not raw_model.strip():
            raise ValueError("Fast model IDs must be non-empty strings.")
        model = raw_model.strip()
        if model not in enabled:
            if explicit:
                raise ValueError(
                    f"Fast model {model!r} must be one of the router's enabled models."
                )
            continue
        config = model_configs.get(model)
        if (
            config is None
            or not config.supports_fast_mode
            or config.fast_mode_cost is None
        ):
            if explicit:
                raise ValueError(f"Router model {model!r} does not support Fast Mode.")
            continue
        selected.add(model)
    return tuple(model for model in models if model in selected)


def _eval_score_thinking_level(
    metadata_json: object,
) -> str | None:
    if not isinstance(metadata_json, dict):
        return None
    value = metadata_json.get("thinking_level")
    if not isinstance(value, str):
        return None
    normalized = value.strip().lower()
    if normalized not in REASONING_EFFORT_VALUES:
        return None
    return normalized


def _normalize_eval_ids(eval_ids: list[str] | None) -> tuple[str, ...]:
    if eval_ids is None:
        return ()
    normalized: list[str] = []
    for eval_id in eval_ids:
        if not isinstance(eval_id, str):
            raise ValueError("Imported eval ids must be strings.")
        stripped = eval_id.strip()
        if not stripped:
            raise ValueError("Imported eval ids must be non-empty.")
        if stripped not in normalized:
            normalized.append(stripped)
    if len(normalized) > ROUTER_EVAL_IMPORTS_MAX_COUNT:
        raise ValueError(
            f"A router can import at most {ROUTER_EVAL_IMPORTS_MAX_COUNT} evals."
        )
    return tuple(normalized)


def _normalize_name(value: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError("Router name must be non-empty.")
    return normalized


async def _router_model_settings_for(
    session: AsyncSession, router_id: str
) -> tuple[tuple[str, str, bool], ...]:
    result = await session.execute(
        select(
            ModelRouterEnabledModel.model_id,
            ModelRouterEnabledModel.provider,
            ModelRouterEnabledModel.fast_mode,
        )
        .where(ModelRouterEnabledModel.router_id == router_id)
        .order_by(
            ModelRouterEnabledModel.row_index.asc(),
            ModelRouterEnabledModel.model_id.asc(),
        )
    )
    return tuple(
        (model_id, provider, fast_mode) for model_id, provider, fast_mode in result
    )


async def _replace_router_enabled_models(
    session: AsyncSession,
    *,
    router_id: str,
    model_ids: tuple[str, ...],
    model_providers: Mapping[str, str],
    fast_model_ids: tuple[str, ...],
) -> None:
    await session.execute(
        delete(ModelRouterEnabledModel).where(
            ModelRouterEnabledModel.router_id == router_id
        )
    )
    fast_models = set(fast_model_ids)
    for index, model_id in enumerate(model_ids):
        session.add(
            ModelRouterEnabledModel(
                router_id=router_id,
                model_id=model_id,
                provider=model_providers[model_id],
                row_index=index,
                fast_mode=model_id in fast_models,
            )
        )


def _resolve_routing_strategy_config(
    *,
    routing_strategy: str | None,
    custom_config: dict[str, object] | None,
    current_strategy: str | None,
    current_custom_config: CustomRouterConfig | None,
    model_thinking_levels: dict[str, list[str]],
) -> tuple[str, CustomRouterConfig | None]:
    strategy = (
        _normalize_routing_strategy(routing_strategy)
        if routing_strategy is not None
        else (current_strategy or ROUTING_STRATEGY_SLM)
    )
    if strategy != ROUTING_STRATEGY_CUSTOM and custom_config is not None:
        raise ValueError(
            "custom_config is only supported when routing_strategy is 'custom'."
        )
    if strategy == ROUTING_STRATEGY_SLM:
        return strategy, None
    if custom_config is not None:
        return strategy, CustomRouterConfig.normalize(
            custom_config, model_thinking_levels
        )
    if current_custom_config is None:
        raise ValueError("Custom routing requires a custom_config.")
    return strategy, current_custom_config.require_enabled_model_thinking_levels(
        model_thinking_levels
    )


def _stored_speculative_routing(
    *,
    requested: bool | None,
    current: bool | None,
) -> bool:
    if requested is not None:
        return requested
    if current is not None:
        return current
    return True


def _normalize_primary_retries(
    value: int | None,
    *,
    current: int | None = None,
) -> int:
    retries = value if value is not None else current
    if retries is None:
        return ROUTER_PRIMARY_RETRIES_DEFAULT
    if isinstance(retries, bool) or not isinstance(retries, int):
        raise ValueError("primary_retries must be an integer.")
    if retries < 0 or retries > ROUTER_PRIMARY_RETRIES_MAX:
        raise ValueError(
            f"primary_retries must be between 0 and {ROUTER_PRIMARY_RETRIES_MAX}."
        )
    return retries


def _normalize_routing_strategy(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("Routing strategy must be 'slm' or 'custom'.")
    normalized = value.strip().lower()
    if normalized not in SUPPORTED_ROUTING_STRATEGIES:
        raise ValueError("Routing strategy must be 'slm' or 'custom'.")
    return normalized


def _normalize_models(
    models: list[str],
    *,
    existing_models: tuple[str, ...] = (),
    catalog_model_ids: frozenset[str],
) -> tuple[str, ...]:
    normalized = tuple(
        dict.fromkeys(model.strip() for model in models if model.strip())
    )
    if not normalized:
        raise ValueError("At least one model is required.")
    previously_enabled = set(existing_models)
    for model in normalized:
        if model in previously_enabled:
            provider_for_model(model)
        elif model not in catalog_model_ids:
            raise ValueError(f"Unsupported routing model {model!r}.")
    return normalized


def _normalize_provider_key_updates(provider_keys: dict[str, object]) -> dict[str, str]:
    normalized: dict[str, str] = {}
    for provider, value in provider_keys.items():
        name = normalize_provider_name(provider)
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        if not isinstance(value, str):
            raise ValueError(
                f"Provider key for {provider_label(name)} must be a string."
            )
        normalized[name] = value.strip()
    return normalized


def _normalize_provider_credential_ids(
    provider_credential_ids: dict[str, object] | None,
) -> dict[str, str]:
    if provider_credential_ids is None:
        return {}
    normalized: dict[str, str] = {}
    for provider, value in provider_credential_ids.items():
        name = normalize_provider_name(provider)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(
                f"Existing credential for {provider_label(name)} must be a credential ID."
            )
        if name in normalized:
            raise ValueError(
                f"Existing credential for {provider_label(name)} was provided more than once."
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
        name = normalize_provider_name(provider)
        if not isinstance(value, str):
            raise ValueError(
                f"Provider key source for {provider_label(name)} must be 'user' or 'managed'."
            )
        source = value.strip().lower()
        if source not in SUPPORTED_PROVIDER_KEY_SOURCES:
            raise ValueError(
                f"Provider key source for {provider_label(name)} must be 'user' or 'managed'."
            )
        normalized[name] = "managed" if source == "managed" else "user"
    return normalized


def _merge_provider_auth_updates(
    provider_auth: dict[str, object] | None,
    *,
    current: dict[str, _StoredProviderCredential],
) -> dict[str, object] | None:
    if provider_auth is None:
        return None
    merged: dict[str, object] = {}
    for provider, value in provider_auth.items():
        if not isinstance(value, dict):
            merged[provider] = value
            continue
        access_key_id = value.get("access_key_id")
        secret_access_key = value.get("secret_access_key")
        session_token = value.get("session_token")
        secrets_omitted = (
            access_key_id is None
            and secret_access_key is None
            and session_token is None
        )
        secrets_blank = (
            isinstance(access_key_id, str)
            and not access_key_id.strip()
            and isinstance(secret_access_key, str)
            and not secret_access_key.strip()
            and session_token is None
        )
        if not secrets_omitted and not secrets_blank:
            merged[provider] = value
            continue
        name = normalize_provider_name(provider)
        existing = current.get(name)
        existing_auth = existing.aws_sigv4 if existing is not None else None
        if existing_auth is None:
            raise ValueError(
                f"Provider authentication for {provider_label(name)} requires existing AWS credentials for a region-only update."
            )
        merged[provider] = {
            **value,
            "access_key_id": existing_auth.access_key_id,
            "secret_access_key": existing_auth.secret_access_key,
            "session_token": existing_auth.session_token,
        }
    return merged


def _normalize_provider_auth_updates(
    provider_auth: dict[str, object] | None,
) -> dict[str, _StoredProviderCredential]:
    if provider_auth is None:
        return {}
    normalized: dict[str, _StoredProviderCredential] = {}
    for provider, value in provider_auth.items():
        name = normalize_provider_name(provider)
        if name != "amazon-bedrock":
            raise ValueError(
                f"Structured provider authentication is not supported for {provider_label(name)}."
            )
        if not isinstance(value, dict):
            raise ValueError(
                f"Provider authentication for {provider_label(name)} must be an object."
            )
        auth_type = value.get("type")
        if not isinstance(auth_type, str) or auth_type != "aws_sigv4":
            raise ValueError(
                f"Provider authentication for {provider_label(name)} has an unsupported type."
            )
        access_key_id = value.get("access_key_id")
        secret_access_key = value.get("secret_access_key")
        session_token = value.get("session_token")
        region = value.get("region")
        if not isinstance(access_key_id, str) or not access_key_id.strip():
            raise ValueError(
                f"Provider authentication for {provider_label(name)} requires an access key id."
            )
        if not isinstance(secret_access_key, str) or not secret_access_key.strip():
            raise ValueError(
                f"Provider authentication for {provider_label(name)} requires a secret access key."
            )
        if session_token is not None and not (
            isinstance(session_token, str) and session_token.strip()
        ):
            raise ValueError(
                f"Provider authentication for {provider_label(name)} has an invalid session token."
            )
        if not isinstance(region, str) or not _AWS_REGION_PATTERN.match(region.strip()):
            raise ValueError(
                f"Provider authentication for {provider_label(name)} has an invalid AWS region."
            )
        normalized[name] = _StoredProviderCredential(
            source="user",
            aws_sigv4=_AwsSigV4ProviderAuth(
                access_key_id=access_key_id.strip(),
                secret_access_key=secret_access_key.strip(),
                session_token=(
                    session_token.strip() if isinstance(session_token, str) else None
                ),
                region=region.strip(),
            ),
        )
    return normalized


_AWS_REGION_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)+-[0-9]+$")


def _normalize_stored_provider_credentials(
    stored: dict[str, object],
) -> dict[str, _StoredProviderCredential]:
    normalized: dict[str, _StoredProviderCredential] = {}
    for provider, value in stored.items():
        name = normalize_provider_name(provider)
        if isinstance(value, str):
            key = value.strip()
            if key:
                normalized[name] = _StoredProviderCredential(source="user", key=key)
            continue
        if not isinstance(value, dict):
            raise ValueError(
                f"Stored router provider credential for {provider_label(name)} must be a string or object."
            )
        raw_source = value.get("source")
        if not isinstance(raw_source, str):
            raise ValueError(
                f"Stored router provider credential for {provider_label(name)} is missing source."
            )
        source = raw_source.strip().lower()
        if source not in SUPPORTED_PROVIDER_KEY_SOURCES:
            raise ValueError(
                f"Stored router provider credential for {provider_label(name)} has an unsupported source."
            )
        if source == "managed":
            normalized[name] = _StoredProviderCredential(source="managed")
            continue
        raw_key = value.get("key")
        raw_credential_id = value.get("credential_id")
        raw_auth = value.get("auth")
        key = raw_key.strip() if isinstance(raw_key, str) else None
        credential_id = (
            raw_credential_id.strip() if isinstance(raw_credential_id, str) else None
        )
        credential_methods = [bool(key), bool(credential_id), raw_auth is not None]
        if sum(credential_methods) != 1:
            raise ValueError(
                f"Stored router provider credential for {provider_label(name)} must contain exactly one key or credential ID, or one structured authentication object."
            )
        if raw_auth is not None:
            auth_credential = _normalize_provider_auth_updates({name: raw_auth})[name]
            normalized[name] = auth_credential
            continue
        normalized[name] = _StoredProviderCredential(
            source="user",
            key=key,
            credential_id=credential_id,
        )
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
        if credential.source == "subscription":
            raise ValueError(
                "Personal subscription credentials are resolved per request and "
                "must not be stored on the router."
            )
        if credential.credential_id is not None:
            serialized[provider] = {
                "source": "user",
                "credential_id": credential.credential_id,
            }
            continue
        if credential.aws_sigv4 is not None:
            serialized[provider] = {
                "source": "user",
                "auth": {
                    "type": "aws_sigv4",
                    "access_key_id": credential.aws_sigv4.access_key_id,
                    "secret_access_key": credential.aws_sigv4.secret_access_key,
                    **(
                        {"session_token": credential.aws_sigv4.session_token}
                        if credential.aws_sigv4.session_token is not None
                        else {}
                    ),
                    "region": credential.aws_sigv4.region,
                },
            }
            continue
        if credential.key is None:
            raise ValueError(
                f"Provider key for {provider_label(provider)} is required by the enabled models."
            )
        serialized[provider] = {"source": "user", "key": credential.key}
    return serialized


def _legacy_compatible_provider_credentials(
    credentials: dict[str, _StoredProviderCredential],
) -> dict[str, _StoredProviderCredential]:
    """Keep SigV4 inline until every deployed reader understands typed payloads.

    The previous backend can resolve organization credential IDs as API keys,
    but it would treat a structured AWS payload as a bearer key. New readers
    use normalized bindings first; this encrypted legacy copy exists only for
    rolling-deploy compatibility and is removed with the legacy router column.
    """
    return {
        provider: (
            _StoredProviderCredential(
                source="user",
                aws_sigv4=credential.aws_sigv4,
            )
            if credential.aws_sigv4 is not None
            else credential
        )
        for provider, credential in credentials.items()
    }


def _provider_key_sources(
    credentials: dict[str, _StoredProviderCredential],
) -> dict[str, ResolvedProviderKeySource]:
    return {provider: credentials[provider].source for provider in sorted(credentials)}


def _provider_credential_ids(
    credentials: dict[str, _StoredProviderCredential],
) -> dict[str, str]:
    return {
        provider: credential.credential_id
        for provider, credential in sorted(credentials.items())
        if credential.credential_id is not None
    }


def _provider_auth_summaries(
    credentials: dict[str, _StoredProviderCredential],
) -> dict[str, dict[str, str]]:
    return {
        provider: {
            "type": "aws_sigv4",
            "region": credential.aws_sigv4.region,
        }
        for provider, credential in sorted(credentials.items())
        if credential.aws_sigv4 is not None
    }


def _credentials_for_providers(
    credentials: dict[str, _StoredProviderCredential], providers: Iterable[str]
) -> dict[str, _StoredProviderCredential]:
    required_providers = set(providers)
    missing = required_providers - set(credentials)
    if missing:
        provider = sorted(missing)[0]
        raise ValueError(
            f"Stored router provider credentials for {provider_label(provider)} are missing."
        )
    return {provider: credentials[provider] for provider in sorted(required_providers)}


def _provider_managed_key_support(
    model_configs: dict[str, RouterModelExecutionConfig],
) -> dict[str, bool]:
    support: dict[str, bool] = {}
    for config in model_configs.values():
        support[config.provider] = support.get(config.provider, True) and bool(
            config.supports_managed_key
        )
    return support


def _custom_provider_credential_ids(
    model_configs: dict[str, RouterModelExecutionConfig],
) -> dict[str, str]:
    credentials: dict[str, str] = {}
    for config in model_configs.values():
        if config.credential_id is None:
            continue
        existing = credentials.get(config.provider)
        if existing is not None and existing != config.credential_id:
            raise ValueError(
                f"Custom provider {provider_label(config.provider)} has multiple credentials."
            )
        credentials[config.provider] = config.credential_id
    return credentials


def _validate_managed_key_sources_supported(
    credentials: dict[str, _StoredProviderCredential],
    model_configs: dict[str, RouterModelExecutionConfig],
) -> None:
    support = _provider_managed_key_support(model_configs)
    for provider, credential in credentials.items():
        if credential.source == "managed" and not support.get(provider, False):
            raise ValueError(
                f"Dari-managed {provider_label(provider)} provider keys are not available for one or more enabled models."
            )


def _selected_provider_key_source(
    *,
    key_update: str | None,
    credential_update: _StoredProviderCredential | None,
    source_update: ProviderKeySource | None,
    current: _StoredProviderCredential | None,
) -> ProviderKeySource:
    if source_update is not None:
        return source_update
    if (
        key_update is not None
        or credential_update is not None
        or (current is not None and current.aws_sigv4 is not None)
    ):
        return "user"
    if current is not None:
        return current.source
    return "user"


def _serialize_aws_sigv4_credential_payload(
    auth: _AwsSigV4ProviderAuth,
) -> str:
    return json.dumps(
        {
            "type": "aws_sigv4",
            "access_key_id": auth.access_key_id,
            "secret_access_key": auth.secret_access_key,
            **(
                {"session_token": auth.session_token}
                if auth.session_token is not None
                else {}
            ),
            "region": auth.region,
        },
        sort_keys=True,
        separators=(",", ":"),
    )


def _parse_aws_sigv4_credential_payload(
    plaintext: str,
) -> _AwsSigV4ProviderAuth:
    try:
        decoded = json.loads(plaintext)
    except json.JSONDecodeError as exc:
        raise ValueError("Stored AWS credential payload is invalid.") from exc
    normalized = _normalize_provider_auth_updates({"amazon-bedrock": decoded})
    credential = normalized["amazon-bedrock"]
    if credential.aws_sigv4 is None:
        raise ValueError("Stored AWS credential payload is invalid.")
    return credential.aws_sigv4


def _resolved_organization_provider_credential(
    stored: ResolvedOrganizationCredential,
    *,
    credential_id: str,
) -> _StoredProviderCredential:
    value = stored.value.strip()
    if not value:
        raise ValueError(f"Credential {stored.name} is empty.")
    if stored.auth_scheme == "aws_sigv4":
        return _StoredProviderCredential(
            source="user",
            credential_id=credential_id,
            aws_sigv4=_parse_aws_sigv4_credential_payload(value),
        )
    return _StoredProviderCredential(
        source="user",
        key=value,
        credential_id=credential_id,
        oauth_provider=stored.oauth_provider,
    )


def _migrated_router_credential_name(router_id: str, provider: str) -> str:
    suffix = hashlib.sha256(f"{router_id}:{provider}".encode()).hexdigest()[:12]
    normalized_provider = re.sub(r"[^A-Z0-9]+", "_", provider.upper()).strip("_")
    return f"MIGRATED_{normalized_provider}_{suffix.upper()}"


def _validate_organization_credential_provider(
    provider: str,
    *,
    credential_name: str,
    credential_kind: str,
    credential_provider: str | None = None,
    auth_scheme: str | None = None,
) -> None:
    if credential_kind != "secret":
        raise ValueError(
            f"Credential {credential_name} is not compatible with {provider_label(provider)}."
        )
    if credential_provider is not None and credential_provider != provider:
        raise ValueError(
            f"Credential {credential_name} is not compatible with {provider_label(provider)}."
        )
    if auth_scheme == "aws_sigv4" and provider != "amazon-bedrock":
        raise ValueError(
            f"Credential {credential_name} is not compatible with {provider_label(provider)}."
        )


def _model_configs_for_credentials(
    model_configs: dict[str, RouterModelExecutionConfig],
    credentials: dict[str, _StoredProviderCredential],
) -> dict[str, RouterModelExecutionConfig]:
    oauth_providers = {
        provider: credential.oauth_provider
        for provider, credential in credentials.items()
        if credential.oauth_provider is not None
    }
    if not oauth_providers:
        return model_configs
    return {
        model_id: _model_config_for_oauth(config, oauth_providers)
        for model_id, config in model_configs.items()
    }


def _with_subscription_provider_aliases[T](
    mapping: dict[str, T],
    credentials: dict[str, _StoredProviderCredential],
) -> dict[str, T]:
    """Mirror credential entries under the subscription serving provider.

    _model_config_for_oauth rewrites a config's provider (openai ->
    openai-codex) when the stored credential is a personal subscription, and
    the runtime looks provider keys up by that serving provider, so the
    resolution response must carry the credential under both names.
    """
    aliased = dict(mapping)
    for provider, credential in credentials.items():
        if (
            provider == "openai"
            and credential.oauth_provider == SubscriptionOAuthProvider.OPENAI_CODEX
            and provider in aliased
        ):
            aliased["openai-codex"] = aliased[provider]
    return aliased


def _model_config_for_oauth(
    config: RouterModelExecutionConfig,
    oauth_providers: dict[str, SubscriptionOAuthProvider],
) -> RouterModelExecutionConfig:
    oauth_provider = oauth_providers.get(config.provider)
    if (
        config.provider == "openai"
        and oauth_provider == SubscriptionOAuthProvider.OPENAI_CODEX
    ):
        return replace(
            config,
            provider="openai-codex",
            api="openai-codex-responses",
            base_url="https://chatgpt.com/backend-api",
            supports_fast_mode=False,
            fast_mode_cost=None,
        )
    if (
        config.provider == "anthropic"
        and oauth_provider == SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE
    ):
        return replace(
            config,
            supports_fast_mode=False,
            fast_mode_cost=None,
        )
    return config
