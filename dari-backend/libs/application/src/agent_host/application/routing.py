"""Org-scoped model router management."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
import hashlib
from collections.abc import Callable
from typing import Any, Protocol

from sqlalchemy import and_, delete, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import (
    ClientHarness,
    DEFAULT_ROUTER_ALIAS,
    REASONING_EFFORT_VALUES,
    ROUTER_EVAL_IMPORTS_MAX_COUNT,
    ROUTER_PRIMARY_RETRIES_DEFAULT,
    ROUTER_PRIMARY_RETRIES_MAX,
    ROUTING_PREFIX_HASHES_MAX_COUNT,
    ReasoningEffort,
    RoutingRequestBlobFormat,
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

from .cost_events import personal_subscriptions_allowed
from .credentials import CredentialCipher
from .custom_router_config import CustomRouterConfig
from .eval_scores import visible_eval_score_count, visible_eval_scores_by_eval
from .errors import (
    EvalNotFoundError,
    OrganizationCredentialNotFoundError,
    OrganizationNotFoundError,
    PersonalSubscriptionUnavailableError,
    RouterClientKeyConflictError,
)
from .organizations import (
    API_KEY_TYPE_ROUTING,
    OrganizationService,
    _require_admin_membership,
)
from .public_benchmark_evals import PUBLIC_BENCHMARK_EVALS
from .routing_model_catalog import (
    RouterModelCatalogEntry,
    RouterModelCatalogGroup,
    RouterModelCost,
    RouterModelExecutionConfig,
    catalog_document,
    delete_custom_router_model,
    list_router_model_catalog,
    normalize_router_model_thinking_level,
    normalize_provider_name,
    normalize_model_provider_bindings,
    provider_for_model,
    provider_label,
    router_model_suggestions_document,
    router_model_thinking_level_alias_rank,
    router_model_execution_configs,
    router_model_ids,
    upsert_custom_router_model,
)
from .routing_model_catalog.providers import endpoint_from_credential
from .routing_model_catalog.schemas import RouterModelSuggestionsFile
from .routing_request_blobs import routing_request_blob_format
import agent_host.application.routing_credentials as routing_credentials

SUPPORTED_PROVIDER_KEY_SOURCES = {"user", "managed"}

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

ROUTING_STRATEGY_DARI = "dari"
ROUTING_STRATEGY_CUSTOM = "custom"
SUPPORTED_ROUTING_STRATEGIES = {
    ROUTING_STRATEGY_DARI,
    ROUTING_STRATEGY_CUSTOM,
}
ROUTING_SELECTOR_DARI = "dari"
ROUTING_SELECTOR_JEV = "jev"
SUPPORTED_ROUTING_SELECTORS = {
    ROUTING_SELECTOR_DARI,
    ROUTING_SELECTOR_JEV,
}
ROUTER_REQUESTS_DEFAULT_LIMIT = 20
ROUTER_REQUESTS_MAX_LIMIT = 100


class ManagedProviderKeyResolver(Protocol):
    def managed_key_for(self, name: str) -> str | None: ...


class OrganizationCredentialValueResolver(Protocol):
    async def resolve_user_oauth(
        self,
        session: AsyncSession,
        user_id: str,
        provider: SubscriptionOAuthProvider,
        *,
        touch_last_used: bool = True,
    ) -> ResolvedOrganizationCredential: ...

    async def resolve_by_id(
        self,
        session: AsyncSession,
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
class SubscriptionFallback:
    """Served in place of one enabled model while its subscription is exhausted."""

    model: str
    provider: str
    thinking_level: str
    fast_mode: bool = False

    def to_json(self) -> dict[str, object]:
        return {
            "model": self.model,
            "provider": self.provider,
            "thinking_level": self.thinking_level,
            "fast_mode": self.fast_mode,
        }


@dataclass(frozen=True, slots=True)
class ModelRouterSummary:
    id: str
    name: str
    client_key: str | None
    is_default: bool
    enabled_models: tuple[str, ...]
    model_providers: dict[str, str]
    providers: tuple[str, ...]
    provider_key_sources: dict[str, routing_credentials.ProviderKeySource]
    provider_credential_ids: dict[str, str]
    provider_auth: dict[str, dict[str, str]]
    zdr: bool
    evals: tuple[ModelRouterEvalSummary, ...]
    created_by_user_id: str
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None
    routing_strategy: str = ROUTING_STRATEGY_DARI
    routing_selector: str = ROUTING_SELECTOR_DARI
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
    subscription_fallback_models: dict[str, SubscriptionFallback] = field(
        default_factory=dict
    )
    eval_score_imputation: bool = True
    image_capability_filtering: bool = True
    allow_long_context: bool = False
    lease_context_enabled: bool = True
    selector_image_input_enabled: bool = True


# Model providers whose personal subscriptions a router may serve through.
SUBSCRIPTION_FALLBACK_PROVIDERS = ("anthropic", "openai")


@dataclass(frozen=True, slots=True)
class _AttributedUserOAuthResolution:
    credential: routing_credentials.StoredProviderCredential | None = None
    unavailable: bool = False
    # Set when the user's subscription exists but is held out by a usage limit.
    unavailable_until: datetime | None = None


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
    provider_key_sources: dict[str, routing_credentials.ResolvedProviderKeySource]
    zdr: bool
    evals: tuple[ResolvedRouterEval, ...]
    router_id: str
    prefix_hits: tuple[ResolvedRoutingPrefixHit, ...] = ()
    routing_strategy: str = ROUTING_STRATEGY_DARI
    routing_selector: str = ROUTING_SELECTOR_DARI
    custom_config: CustomRouterConfig | None = None
    model_thinking_levels: dict[str, list[str]] = field(default_factory=dict)
    fast_models: tuple[str, ...] = ()
    model_prices: dict[str, RouterModelCost] = field(default_factory=dict)
    model_configs: dict[str, RouterModelExecutionConfig] = field(default_factory=dict)
    speculative_routing: bool = True
    primary_retries: int = ROUTER_PRIMARY_RETRIES_DEFAULT
    model_fallback_enabled: bool = True
    fallback_requires_different_provider: bool = True
    eval_score_imputation: bool = True
    image_capability_filtering: bool = True
    allow_long_context: bool = False
    lease_context_enabled: bool = True
    selector_image_input_enabled: bool = True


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
        include_deprecated: bool = False,
    ) -> tuple[RouterModelCatalogGroup, ...]:
        await _require_admin_membership(
            session, organization_id=organization_id, user_id=user_id
        )
        groups = await list_router_model_catalog(
            session, organization_id=organization_id
        )
        if include_deprecated:
            return groups
        # Deprecated models stay out of the shared catalog list by default so
        # every client (frontend, CLI onboarding) picks from the same set.
        return tuple(
            RouterModelCatalogGroup(
                provider=group.provider,
                provider_label=group.provider_label,
                models=tuple(model for model in group.models if not model.deprecated),
                supports_managed_key=group.supports_managed_key,
                custom=group.custom,
            )
            for group in groups
            if any(not model.deprecated for model in group.models)
        )

    async def list_model_suggestions(
        self,
        session: AsyncSession,
        organization_id: str,
        *,
        user_id: str,
    ) -> RouterModelSuggestionsFile:
        await _require_admin_membership(
            session, organization_id=organization_id, user_id=user_id
        )
        suggestions = router_model_suggestions_document().suggestions
        catalog_models = {model.id: model for model in catalog_document().models}
        for suggestion in suggestions:
            if len(suggestion.eval_ids) > ROUTER_EVAL_IMPORTS_MAX_COUNT:
                raise RuntimeError(
                    f"Router model suggestion {suggestion.id!r} cannot import more than "
                    f"{ROUTER_EVAL_IMPORTS_MAX_COUNT} evals."
                )
            if len(set(suggestion.eval_ids)) != len(suggestion.eval_ids):
                raise RuntimeError(
                    f"Router model suggestion {suggestion.id!r} eval IDs must be unique."
                )
            for eval_id in suggestion.eval_ids:
                eval_config = PUBLIC_BENCHMARK_EVALS.get(eval_id)
                if eval_config is None or not eval_config.enabled:
                    raise RuntimeError(
                        f"Router model suggestion {suggestion.id!r} references "
                        f"unknown or disabled public eval {eval_id!r}."
                    )
            for model_id in suggestion.models:
                model = catalog_models.get(model_id)
                if model is None:
                    raise RuntimeError(
                        f"Router model suggestion {suggestion.id!r} references "
                        f"unknown router model {model_id!r}."
                    )
                if model.deprecated:
                    raise RuntimeError(
                        f"Router model suggestion {suggestion.id!r} references "
                        f"deprecated router model {model_id!r}."
                    )
        return router_model_suggestions_document()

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
        client_key: str | None = None,
        provider_credential_ids: dict[str, object] | None = None,
        provider_auth: dict[str, object] | None = None,
        provider_key_sources: dict[str, object] | None = None,
        eval_ids: list[str] | None = None,
        model_providers: dict[str, str] | None = None,
        routing_strategy: str | None = None,
        routing_selector: str | None = None,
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
        subscription_fallback_models: dict[str, dict[str, object] | None] | None = None,
        eval_score_imputation: bool | None = True,
        image_capability_filtering: bool | None = None,
        allow_long_context: bool | None = None,
        lease_context_enabled: bool | None = None,
        selector_image_input_enabled: bool | None = None,
    ) -> ModelRouterSummary:
        await _require_admin_membership(
            session, organization_id=organization_id, user_id=user_id
        )
        normalized_name = _normalize_name(name)
        normalized_client_key = _normalize_client_key(client_key)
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
        (
            normalized_subscription_fallback_models,
            fallback_model_configs,
        ) = await _normalize_subscription_fallback_models(
            session,
            subscription_fallback_models,
            organization_id=organization_id,
            catalog_model_ids=catalog_model_ids,
            enabled_model_providers=normalized_model_providers,
        )
        active_fallback_model_configs = (
            fallback_model_configs
            if personal_oauth_enabled is not False
            and personal_oauth_fallback_enabled is False
            else {}
        )
        credential_providers = _credential_providers(
            normalized_model_providers, active_fallback_model_configs
        )
        credential_model_configs = {**model_configs, **active_fallback_model_configs}
        strategy, custom_config = _resolve_routing_strategy_config(
            routing_strategy=routing_strategy,
            custom_config=custom_config,
            current_strategy=None,
            current_custom_config=None,
            model_thinking_levels=normalized_model_thinking_levels,
        )
        stored_lease_context = True if lease_context_enabled is None else lease_context_enabled
        stored_selector = _resolve_routing_selector(
            routing_selector=routing_selector,
            current_selector=None,
            strategy=strategy,
            lease_context_enabled=stored_lease_context,
        )
        custom_key_providers = set(
            routing_credentials.custom_provider_credential_ids(credential_model_configs)
        )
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
            credential_providers,
            direct_provider_keys,
            provider_key_sources,
            provider_credential_updates=selected_provider_credentials,
            managed_key_support=routing_credentials.provider_managed_key_support(
                credential_model_configs
            ),
            custom_key_providers=custom_key_providers,
            current_credentials=None,
        )
        now = datetime.now(tz=UTC)
        record = ModelRouter(
            id=generate_prefixed_id("rtr"),
            organization_id=organization_id,
            name=normalized_name,
            client_key=normalized_client_key,
            is_default=False,
            provider_names=sorted(set(credential_providers)),
            routing_strategy=strategy,
            routing_selector=stored_selector,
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
            subscription_fallback_models=(
                {
                    model: fallback.to_json()
                    for model, fallback in normalized_subscription_fallback_models.items()
                }
                or None
            ),
            eval_score_imputation=(
                True if eval_score_imputation is None else eval_score_imputation
            ),
            image_capability_filtering=(
                True
                if image_capability_filtering is None
                else image_capability_filtering
            ),
            allow_long_context=allow_long_context is True,
            lease_context_enabled=stored_lease_context,
            selector_image_input_enabled=(
                True
                if selector_image_input_enabled is None
                else selector_image_input_enabled
            ),
            zdr=False,
            created_by_user_id=user_id,
            created_at=now,
            updated_at=now,
            deleted_at=None,
        )
        session.add(record)
        try:
            await session.flush()
        except IntegrityError as exc:
            if not _is_router_client_key_conflict(exc):
                raise
            await session.rollback()
            raise RouterClientKeyConflictError(
                f"An active router already uses client key {normalized_client_key!r}."
            ) from exc
        provider_credentials = await self._replace_provider_credential_bindings(
            session,
            record=record,
            credentials=provider_credentials,
            user_id=user_id,
        )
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
                "routing_selector": stored_selector,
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
                "allow_long_context": record.allow_long_context,
                "lease_context_enabled": record.lease_context_enabled,
                "selector_image_input_enabled": record.selector_image_input_enabled,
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
        routing_selector: str | None = None,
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
        subscription_fallback_models: dict[str, dict[str, object] | None] | None = None,
        eval_score_imputation: bool | None = None,
        image_capability_filtering: bool | None = None,
        allow_long_context: bool | None = None,
        lease_context_enabled: bool | None = None,
        selector_image_input_enabled: bool | None = None,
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
        (
            normalized_subscription_fallback_models,
            fallback_model_configs,
        ) = await _normalize_subscription_fallback_models(
            session,
            subscription_fallback_models,
            organization_id=organization_id,
            catalog_model_ids=catalog_model_ids,
            enabled_model_providers=normalized_model_providers,
            current=record.subscription_fallback_models,
        )
        personal_subscriptions_enabled = (
            record.personal_oauth_enabled
            if personal_oauth_enabled is None
            else personal_oauth_enabled
        )
        router_credential_fallback_enabled = (
            record.personal_oauth_fallback_enabled
            if personal_oauth_fallback_enabled is None
            else personal_oauth_fallback_enabled
        )
        active_fallback_model_configs = (
            fallback_model_configs
            if personal_subscriptions_enabled and not router_credential_fallback_enabled
            else {}
        )
        credential_providers = _credential_providers(
            normalized_model_providers, active_fallback_model_configs
        )
        credential_model_configs = {**model_configs, **active_fallback_model_configs}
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
        next_lease_context = (
            record.lease_context_enabled
            if lease_context_enabled is None
            else lease_context_enabled
        )
        record.routing_selector = _resolve_routing_selector(
            routing_selector=routing_selector,
            current_selector=record.routing_selector,
            strategy=strategy,
            lease_context_enabled=next_lease_context,
        )
        custom_key_providers = set(
            routing_credentials.custom_provider_credential_ids(credential_model_configs)
        )
        (
            direct_provider_keys,
            selected_provider_credentials,
        ) = await self._provider_credential_updates(
            session,
            organization_id=organization_id,
            provider_keys=provider_keys,
            provider_credential_ids=provider_credential_ids,
            current_credentials=current_provider_credentials,
            provider_auth=routing_credentials.merge_provider_auth_updates(
                provider_auth,
                current=current_provider_credentials,
            ),
        )
        provider_credentials = self._build_provider_credentials(
            credential_providers,
            direct_provider_keys,
            provider_key_sources,
            provider_credential_updates=selected_provider_credentials,
            managed_key_support=routing_credentials.provider_managed_key_support(
                credential_model_configs
            ),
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
        record.provider_names = sorted(set(credential_providers))
        provider_credentials = await self._replace_provider_credential_bindings(
            session,
            record=record,
            credentials=provider_credentials,
            user_id=user_id,
        )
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
        if allow_long_context is not None:
            record.allow_long_context = allow_long_context
        if lease_context_enabled is not None:
            record.lease_context_enabled = lease_context_enabled
        if selector_image_input_enabled is not None:
            record.selector_image_input_enabled = selector_image_input_enabled
        if personal_oauth_fallback_enabled is not None:
            record.personal_oauth_fallback_enabled = personal_oauth_fallback_enabled
        record.subscription_fallback_models = {
            model: fallback.to_json()
            for model, fallback in normalized_subscription_fallback_models.items()
        } or None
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
        conversation_id: str | None = None,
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
            conversation_id=conversation_id,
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
        conversation_id: str | None = None,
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
            conversation_id=conversation_id,
            client_harness=client_harness,
        )

    async def _resolved_router(
        self,
        session: AsyncSession,
        router: ModelRouter,
        *,
        credential_user_id: str | None,
        prefix_hashes: list[str] | None = None,
        conversation_id: str | None = None,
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
        swapped_fallbacks: tuple[SubscriptionFallback, ...] = ()
        # Without the Pro plan (or an admin override) a connected subscription
        # is left untouched and the router's own credential serves the request.
        if router.personal_oauth_enabled and await personal_subscriptions_allowed(
            session, organization_id=router.organization_id
        ):
            oauth_providers = {
                "openai": SubscriptionOAuthProvider.OPENAI_CODEX,
            }
            if client_harness == "claude_code":
                oauth_providers["anthropic"] = (
                    SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE
                )
            fallback_models = _expanded_subscription_fallback_models(
                _stored_subscription_fallback_models(
                    router.subscription_fallback_models
                ),
                model_providers,
            )
            exhausted_providers: list[str] = []
            for model_provider, oauth_provider in oauth_providers.items():
                resolution = await self._resolve_attributed_user_oauth_credential(
                    session,
                    credential_user_id=credential_user_id,
                    execution_providers={
                        model_configs[model].provider for model in routable_models
                    },
                    model_provider=model_provider,
                    oauth_provider=oauth_provider,
                    fallback_enabled=router.personal_oauth_fallback_enabled,
                )
                if resolution.credential is not None:
                    credentials[model_provider] = resolution.credential
                elif (
                    resolution.unavailable
                    and not router.personal_oauth_fallback_enabled
                ):
                    exhausted_providers.append(model_provider)
            if exhausted_providers:
                # Each exhausted model is replaced by its own fallback; the
                # router's credential for that fallback's provider carries it.
                (
                    routable_models,
                    model_configs,
                    swapped_fallbacks,
                ) = await _swap_subscription_fallbacks(
                    session,
                    organization_id=router.organization_id,
                    routable_models=routable_models,
                    model_configs=model_configs,
                    exhausted_providers=exhausted_providers,
                    fallback_models=fallback_models,
                )
                if not routable_models:
                    raise PersonalSubscriptionUnavailableError(
                        "Your personal subscription is unavailable, and no fallback "
                        "model remains on this router. Reconnect it at "
                        "https://app.dari.dev/credentials, or configure a subscription "
                        "fallback model on the router."
                    )
        custom_credentials = await self._custom_provider_credentials(
            session,
            organization_id=router.organization_id,
            model_configs=model_configs,
        )
        credentials = credentials | custom_credentials
        active_credentials = routing_credentials.credentials_for_providers(
            credentials,
            (model_configs[model].provider for model in routable_models),
        )
        routing_credentials.validate_managed_key_sources_supported(
            active_credentials, model_configs
        )
        active_credentials = await self._resolve_referenced_provider_credentials(
            session,
            organization_id=router.organization_id,
            credentials=active_credentials,
            custom_providers=set(custom_credentials),
        )
        # A swapped-in fallback runs with exactly the one thinking level and
        # Fast Mode setting it was configured with.
        stored_thinking_levels = router.model_thinking_levels or {}
        model_thinking_levels = _normalize_model_thinking_levels(
            None,
            models=routable_models,
            model_configs=model_configs,
            current={
                **(
                    stored_thinking_levels
                    if isinstance(stored_thinking_levels, dict)
                    else {}
                ),
                **{
                    fallback.model: [fallback.thinking_level]
                    for fallback in swapped_fallbacks
                },
            },
        )
        runtime_model_configs = routing_credentials.model_configs_for_credentials(
            model_configs,
            active_credentials,
        )
        fast_models = _normalize_fast_models(
            None,
            models=routable_models,
            model_configs=runtime_model_configs,
            current=(
                *stored_fast_models,
                *(
                    fallback.model
                    for fallback in swapped_fallbacks
                    if fallback.fast_mode
                ),
            ),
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
            provider_keys=routing_credentials.with_subscription_provider_aliases(
                self._resolved_provider_keys(active_credentials),
                active_credentials,
            ),
            provider_auth=self._resolved_provider_auth(active_credentials),
            provider_key_sources=routing_credentials.with_subscription_provider_aliases(
                routing_credentials.provider_key_sources(active_credentials),
                active_credentials,
            ),
            zdr=router.zdr,
            evals=tuple(
                await self._resolved_router_evals(
                    session,
                    router_id=router.id,
                    enabled_models=routable_models,
                    model_configs=model_configs,
                    include_reference_scores=router.eval_score_imputation,
                )
            ),
            router_id=router.id,
            prefix_hits=await self._fresh_prefix_hits(
                session,
                router_id=router.id,
                prefix_hashes=prefix_hashes,
                conversation_id=conversation_id,
                model_configs=model_configs,
            ),
            routing_strategy=router.routing_strategy,
            routing_selector=router.routing_selector,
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
            allow_long_context=router.allow_long_context,
            lease_context_enabled=router.lease_context_enabled,
            selector_image_input_enabled=router.selector_image_input_enabled,
        )
        return resolved

    async def _fresh_prefix_hits(
        self,
        session: AsyncSession,
        *,
        router_id: str,
        prefix_hashes: list[str] | None,
        conversation_id: str | None,
        model_configs: dict[str, RouterModelExecutionConfig],
    ) -> tuple[ResolvedRoutingPrefixHit, ...]:
        """Entries matching the lookup hashes on either hash tier.

        The cutoff is the conversation-identity lookback, not the cache
        warmth window: the runtime downgrades hits older than the warmth
        window to identity-only itself, using each hit's updated_at.
        """
        if not prefix_hashes and not conversation_id:
            return ()
        cutoff = datetime.now(tz=UTC) - ROUTING_CONVERSATION_LOOKBACK
        base_query = (
            select(RoutingPrefixEntry)
            .where(
                RoutingPrefixEntry.router_id == router_id,
                RoutingPrefixEntry.updated_at > cutoff,
            )
            .order_by(
                RoutingPrefixEntry.updated_at.desc(),
                RoutingPrefixEntry.message_depth.desc(),
            )
        )
        entries: list[RoutingPrefixEntry] = []
        if prefix_hashes:
            prefix_result = await session.execute(
                base_query.where(
                    or_(
                        RoutingPrefixEntry.prefix_hash.in_(prefix_hashes),
                        RoutingPrefixEntry.loose_prefix_hash.in_(prefix_hashes),
                    )
                ).limit(ROUTING_PREFIX_HASHES_MAX_COUNT)
            )
            entries.extend(prefix_result.scalars())
        if conversation_id:
            conversation_result = await session.execute(
                base_query.where(
                    RoutingPrefixEntry.conversation_id == conversation_id,
                ).limit(ROUTING_PREFIX_HASHES_MAX_COUNT)
            )
            entries.extend(conversation_result.scalars())
        unique_entries = {
            (entry.conversation_id, entry.prefix_hash, entry.message_depth): entry
            for entry in entries
        }.values()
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
            for entry in unique_entries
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
            provider: routing_credentials.StoredProviderCredential(source="user")
            for provider in routing_credentials.custom_provider_credential_ids(
                model_configs
            )
        }
        all_credentials = credentials | custom_credentials
        fallback_models = _stored_subscription_fallback_models(
            record.subscription_fallback_models
        )
        fallback_model_configs = await router_model_execution_configs(
            session,
            tuple(
                dict.fromkeys(fallback.model for fallback in fallback_models.values())
            ),
            organization_id=record.organization_id,
            model_providers={
                fallback.model: fallback.provider
                for fallback in fallback_models.values()
            },
        )
        # Summaries render stored state even when credentials have drifted from
        # enabled models; only resolve enforces that every provider has a key.
        active_fallback_model_configs = (
            fallback_model_configs
            if record.personal_oauth_enabled
            and not record.personal_oauth_fallback_enabled
            else {}
        )
        active_credentials = {
            provider: all_credentials[provider]
            for provider in sorted(
                _credential_providers(model_providers, active_fallback_model_configs)
            )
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
            client_key=record.client_key,
            is_default=record.is_default,
            enabled_models=enabled_models,
            model_providers=model_providers,
            providers=tuple(sorted(active_credentials)),
            provider_key_sources=routing_credentials.provider_key_sources(
                active_credentials
            ),
            provider_credential_ids=routing_credentials.provider_credential_ids(
                active_credentials
            ),
            provider_auth=routing_credentials.provider_auth_summaries(
                active_credentials
            ),
            zdr=record.zdr,
            evals=tuple(await self._router_eval_summaries(session, record.id)),
            created_by_user_id=record.created_by_user_id,
            created_at=record.created_at,
            updated_at=record.updated_at,
            deleted_at=record.deleted_at,
            routing_strategy=record.routing_strategy,
            routing_selector=record.routing_selector,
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
            subscription_fallback_models=_expanded_subscription_fallback_models(
                _stored_subscription_fallback_models(
                    record.subscription_fallback_models
                ),
                model_providers,
            ),
            eval_score_imputation=record.eval_score_imputation,
            image_capability_filtering=record.image_capability_filtering,
            allow_long_context=record.allow_long_context,
            lease_context_enabled=record.lease_context_enabled,
            selector_image_input_enabled=record.selector_image_input_enabled,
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
        include_reference_scores: bool = False,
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
            model_ids=None if include_reference_scores else enabled_models,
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
                            include_reference_scores=include_reference_scores,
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
        *,
        include_reference_scores: bool = False,
    ) -> list[ResolvedRouterEvalScore]:
        resolved: dict[
            tuple[str, str | None],
            tuple[tuple[int, int], ResolvedRouterEvalScore],
        ] = {}
        enabled_model_set = set(enabled_models)
        for score in scores:
            if not include_reference_scores and score.model_id not in enabled_model_set:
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
    ) -> dict[str, routing_credentials.StoredProviderCredential]:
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
        if not binding_rows:
            return {
                provider: routing_credentials.StoredProviderCredential(source="managed")
                for provider in record.provider_names
            }
        credentials: dict[str, routing_credentials.StoredProviderCredential] = {}
        for binding, credential in binding_rows:
            if binding.source == "managed":
                credentials[binding.provider] = (
                    routing_credentials.StoredProviderCredential(source="managed")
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

    async def _stored_provider_credential(
        self,
        record: OrganizationCredential,
    ) -> routing_credentials.StoredProviderCredential:
        if record.credential_kind != "secret":
            raise ValueError(f"Credential {record.name} is not a provider secret.")
        if (
            record.auth_scheme not in routing_credentials.AWS_AUTH_SCHEMES
            and record.auth_scheme != routing_credentials.AZURE_API_KEY_SCHEME
        ):
            return routing_credentials.StoredProviderCredential(
                source="user",
                credential_id=record.id,
            )
        plaintext = await self._cipher.decrypt(
            record.ciphertext,
            key_name=record.kms_key_name,
        )
        if record.auth_scheme == routing_credentials.AZURE_API_KEY_SCHEME:
            return routing_credentials.azure_stored_provider_credential(
                plaintext,
                credential_id=record.id,
            )
        if record.auth_scheme == "aws_assume_role":
            return routing_credentials.StoredProviderCredential(
                source="user",
                credential_id=record.id,
                aws_assume_role=(
                    routing_credentials.parse_aws_assume_role_credential_payload(
                        plaintext
                    )
                ),
            )
        return routing_credentials.StoredProviderCredential(
            source="user",
            credential_id=record.id,
            aws_sigv4=routing_credentials.parse_aws_sigv4_credential_payload(plaintext),
        )

    async def _replace_provider_credential_bindings(
        self,
        session: AsyncSession,
        *,
        record: ModelRouter,
        credentials: dict[str, routing_credentials.StoredProviderCredential],
        user_id: str,
    ) -> dict[str, routing_credentials.StoredProviderCredential]:
        """Persist references only, translating legacy inline inputs atomically."""
        await session.execute(
            delete(ModelRouterProviderCredentialBinding).where(
                ModelRouterProviderCredentialBinding.router_id == record.id
            )
        )
        now = datetime.now(tz=UTC)
        stored: dict[str, routing_credentials.StoredProviderCredential] = {}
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
                persisted = await self._upsert_inline_provider_credential(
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
            stored[provider] = routing_credentials.StoredProviderCredential(
                source="user",
                credential_id=credential_id,
                aws_sigv4=credential.aws_sigv4,
                aws_assume_role=credential.aws_assume_role,
            )
        await session.flush()
        return stored

    async def _upsert_inline_provider_credential(
        self,
        session: AsyncSession,
        *,
        record: ModelRouter,
        provider: str,
        credential: routing_credentials.StoredProviderCredential,
        user_id: str,
        now: datetime,
    ) -> OrganizationCredential:
        origin_key = f"router:{record.id}:provider:{provider}"
        persisted = await session.scalar(
            select(OrganizationCredential).where(
                OrganizationCredential.migration_key == origin_key
            )
        )
        if credential.aws_sigv4 is not None:
            plaintext = routing_credentials.serialize_aws_sigv4_credential_payload(
                credential.aws_sigv4
            )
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
                name=routing_credentials.inline_router_credential_name(
                    record.id, provider
                ),
                label=f"{record.name} · {provider_label(provider)}",
                provider=provider,
                auth_scheme=auth_scheme,
                safe_metadata=safe_metadata,
                payload_version=1,
                migration_key=origin_key,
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
        provider_credential_updates: dict[
            str, routing_credentials.StoredProviderCredential
        ],
        managed_key_support: dict[str, bool],
        custom_key_providers: set[str],
        current_credentials: dict[str, routing_credentials.StoredProviderCredential]
        | None,
    ) -> dict[str, routing_credentials.StoredProviderCredential]:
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
                f"Provider credentials for {provider_label(provider)} do not match any enabled or subscription fallback model."
            )

        current = current_credentials or {}
        credentials: dict[str, routing_credentials.StoredProviderCredential] = {}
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
        credential_update: routing_credentials.StoredProviderCredential | None,
        source_update: routing_credentials.ProviderKeySource | None,
        managed_key_supported: bool,
        current: routing_credentials.StoredProviderCredential | None,
    ) -> routing_credentials.StoredProviderCredential:
        source = routing_credentials.selected_provider_key_source(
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
            return routing_credentials.StoredProviderCredential(source="managed")
        if credential_update is not None and credential_update.aws_sigv4 is not None:
            if provider != "amazon-bedrock":
                raise ValueError(
                    f"Structured provider authentication is not supported for {provider_label(provider)}."
                )
            return routing_credentials.StoredProviderCredential(
                source="user",
                credential_id=credential_update.credential_id,
                aws_sigv4=credential_update.aws_sigv4,
            )
        if key_update is not None:
            if endpoint_from_credential(provider):
                raise ValueError(
                    f"{provider_label(provider)} requires a saved credential that "
                    "carries the resource endpoint."
                )
            return routing_credentials.StoredProviderCredential(
                source="user", key=key_update
            )
        if credential_update is not None:
            return credential_update
        if (
            current is not None
            and current.source == "user"
            and (
                current.key is not None
                or current.credential_id is not None
                or current.aws_auth is not None
            )
        ):
            return current
        raise ValueError(
            f"Provider key for {provider_label(provider)} is required by the "
            "enabled or subscription fallback models."
        )

    async def _resolve_attributed_user_oauth_credential(
        self,
        session: AsyncSession,
        *,
        credential_user_id: str | None,
        execution_providers: set[str],
        model_provider: str,
        oauth_provider: SubscriptionOAuthProvider,
        fallback_enabled: bool,
    ) -> _AttributedUserOAuthResolution:
        if model_provider not in execution_providers:
            return _AttributedUserOAuthResolution()
        provider_name = provider_label(model_provider)
        if credential_user_id is None:
            if fallback_enabled:
                return _AttributedUserOAuthResolution()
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
                session,
                credential_user_id,
                oauth_provider,
            )
            if (
                stored.credential_scope != "user"
                or stored.owner_user_id != credential_user_id
                or stored.oauth_provider != oauth_provider
                or (stored.unavailable_until is None and not stored.value.strip())
            ):
                raise ValueError(
                    f"The user's {provider_name} subscription credential is invalid."
                )
        except (OrganizationCredentialNotFoundError, RuntimeError, ValueError):
            if fallback_enabled:
                return _AttributedUserOAuthResolution()
            return _AttributedUserOAuthResolution(unavailable=True)

        if stored.unavailable_until is not None:
            return _AttributedUserOAuthResolution(
                unavailable=True,
                unavailable_until=stored.unavailable_until,
            )
        return _AttributedUserOAuthResolution(
            credential=routing_credentials.StoredProviderCredential(
                source="subscription",
                key=stored.value.strip(),
                oauth_provider=oauth_provider,
            )
        )

    async def _custom_provider_credentials(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
        model_configs: dict[str, RouterModelExecutionConfig],
    ) -> dict[str, routing_credentials.StoredProviderCredential]:
        credential_ids = routing_credentials.custom_provider_credential_ids(
            model_configs
        )
        if not credential_ids:
            return {}
        if self._organization_credential_resolver is None:
            raise RuntimeError(
                "Organization credential resolution is not configured for routers."
            )

        credentials: dict[str, routing_credentials.StoredProviderCredential] = {}
        for provider, credential_id in credential_ids.items():
            try:
                stored = await self._organization_credential_resolver.resolve_by_id(
                    session,
                    organization_id,
                    credential_id,
                )
            except OrganizationCredentialNotFoundError as exc:
                raise ValueError(
                    f"Custom provider {provider_label(provider)} credential is missing."
                ) from exc
            routing_credentials.validate_organization_credential_provider(
                provider,
                credential_name=stored.name,
                credential_kind=stored.credential_kind,
                credential_provider=stored.provider,
                auth_scheme=stored.auth_scheme,
                allow_custom_bedrock=True,
            )
            credentials[provider] = (
                routing_credentials.resolved_organization_provider_credential(
                    stored,
                    credential_id=credential_id,
                )
            )
        return credentials

    async def _selected_organization_provider_credentials(
        self,
        session: AsyncSession,
        *,
        organization_id: str,
        provider_credential_ids: dict[str, object] | None,
        current_credentials: dict[str, routing_credentials.StoredProviderCredential] | None,
    ) -> dict[str, routing_credentials.StoredProviderCredential]:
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
        provider_credentials: dict[
            str, routing_credentials.StoredProviderCredential
        ] = {}
        for provider, credential_id in selected.items():
            record = records_by_id.get(credential_id)
            if record is None:
                raise ValueError(
                    f"Selected credential for {provider_label(provider)} is unavailable."
                )
            routing_credentials.validate_organization_credential_provider(
                provider,
                credential_name=record.name,
                credential_kind=record.credential_kind,
                credential_provider=record.provider,
                auth_scheme=record.auth_scheme,
            )
            current = (current_credentials or {}).get(provider)
            if record.provider is None and (
                current is None or current.credential_id != credential_id
            ):
                raise ValueError(
                    f"Credential {record.name} is not a provider credential."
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
        current_credentials: dict[str, routing_credentials.StoredProviderCredential] | None = None,
    ) -> tuple[dict[str, str], dict[str, routing_credentials.StoredProviderCredential]]:
        direct_provider_keys = _normalize_provider_key_updates(provider_keys)
        selected_provider_credentials = (
            await self._selected_organization_provider_credentials(
                session,
                organization_id=organization_id,
                provider_credential_ids=provider_credential_ids,
                current_credentials=current_credentials,
            )
        )
        structured_provider_credentials = (
            routing_credentials.normalize_provider_auth_updates(provider_auth)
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
        credentials: dict[str, routing_credentials.StoredProviderCredential],
        custom_providers: set[str],
    ) -> dict[str, routing_credentials.StoredProviderCredential]:
        resolved: dict[str, routing_credentials.StoredProviderCredential] = {}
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
                    session,
                    organization_id,
                    credential.credential_id,
                )
            routing_credentials.validate_organization_credential_provider(
                provider,
                credential_name=stored.name,
                credential_kind=stored.credential_kind,
                credential_provider=stored.provider,
                auth_scheme=stored.auth_scheme,
                allow_custom_bedrock=provider in custom_providers,
            )
            resolved[provider] = (
                routing_credentials.resolved_organization_provider_credential(
                    stored,
                    credential_id=credential.credential_id,
                )
            )
        return resolved

    def _resolved_provider_keys(
        self, credentials: dict[str, routing_credentials.StoredProviderCredential]
    ) -> dict[str, str]:
        return {
            provider: self._resolved_provider_key(provider, credential)
            for provider, credential in credentials.items()
            if credential.aws_auth is None
        }

    def _resolved_provider_auth(
        self, credentials: dict[str, routing_credentials.StoredProviderCredential]
    ) -> dict[str, dict[str, str | None]]:
        resolved: dict[str, dict[str, str | None]] = {}
        for provider, credential in credentials.items():
            if credential.aws_sigv4 is not None:
                resolved[provider] = {
                    "type": "aws_sigv4",
                    "access_key_id": credential.aws_sigv4.access_key_id,
                    "secret_access_key": credential.aws_sigv4.secret_access_key,
                    "session_token": credential.aws_sigv4.session_token,
                    "region": credential.aws_sigv4.region,
                }
            elif credential.aws_assume_role is not None:
                resolved[provider] = {
                    "type": "aws_assume_role",
                    "role_arn": credential.aws_assume_role.role_arn,
                    "external_id": credential.aws_assume_role.external_id,
                    "region": credential.aws_assume_role.region,
                }
        return resolved

    def _resolved_provider_key(
        self, provider: str, credential: routing_credentials.StoredProviderCredential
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
    return ROUTING_STRATEGY_DARI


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


def _credential_providers(
    model_providers: dict[str, str],
    fallback_model_configs: dict[str, RouterModelExecutionConfig],
) -> tuple[str, ...]:
    """Providers the router must hold a credential for: every enabled model's
    provider plus each subscription fallback's provider."""
    return tuple(
        dict.fromkeys(
            [
                *model_providers.values(),
                *(config.provider for config in fallback_model_configs.values()),
            ]
        )
    )


def _parse_stored_subscription_fallback(raw: object) -> SubscriptionFallback | None:
    if not isinstance(raw, dict):
        return None
    model = raw.get("model")
    execution_provider = raw.get("provider")
    thinking_level = raw.get("thinking_level")
    if not (
        isinstance(model, str)
        and model.strip()
        and isinstance(execution_provider, str)
        and execution_provider.strip()
        and isinstance(thinking_level, str)
        and thinking_level in REASONING_EFFORT_VALUES
    ):
        return None
    return SubscriptionFallback(
        model=model.strip(),
        provider=execution_provider.strip(),
        thinking_level=thinking_level,
        fast_mode=raw.get("fast_mode") is True,
    )


def _stored_subscription_fallback_models(
    value: object,
) -> dict[str, SubscriptionFallback]:
    """Stored state replays leniently: malformed entries drop, never fail.

    Keys are source model IDs, or legacy subscription provider names.
    """
    if not isinstance(value, dict):
        return {}
    stored: dict[str, SubscriptionFallback] = {}
    for key, raw in value.items():
        if not isinstance(key, str) or not key.strip():
            continue
        fallback = _parse_stored_subscription_fallback(raw)
        if fallback is None:
            continue
        stored[key.strip()] = fallback
    return stored


def _expanded_subscription_fallback_models(
    stored: Mapping[str, SubscriptionFallback],
    enabled_model_providers: Mapping[str, str],
) -> dict[str, SubscriptionFallback]:
    """Copy legacy provider-wide entries onto enabled models; model IDs win."""
    expanded: dict[str, SubscriptionFallback] = {}
    for model, provider in enabled_model_providers.items():
        if model in stored:
            expanded[model] = stored[model]
        elif provider in stored:
            expanded[model] = stored[provider]
    return expanded


def _fallback_provider_bindings(
    fallbacks: Mapping[str, SubscriptionFallback],
) -> dict[str, str]:
    bindings: dict[str, str] = {}
    for fallback in fallbacks.values():
        bound = bindings.get(fallback.model)
        if bound is not None and bound != fallback.provider:
            raise ValueError(
                f"Subscription fallback model {fallback.model!r} must use one "
                "execution provider across subscriptions."
            )
        bindings[fallback.model] = fallback.provider
    return bindings


def _raw_subscription_fallback_entry(
    raw: object,
    *,
    catalog_model_ids: frozenset[str],
    label: str,
) -> dict[str, object]:
    if not isinstance(raw, dict):
        raise ValueError(f"Subscription fallback for {label} must be an object.")
    model = raw.get("model")
    if not isinstance(model, str) or not model.strip():
        raise ValueError(f"Subscription fallback for {label} must name a model.")
    if model.strip() not in catalog_model_ids:
        raise ValueError(f"Unsupported routing model {model.strip()!r}.")
    return {**raw, "model": model.strip()}


def _collect_subscription_fallback_requests(
    value: dict[object, object],
    *,
    catalog_model_ids: frozenset[str],
    enabled_model_providers: Mapping[str, str],
    current: object,
) -> dict[str, dict[str, object]]:
    requested: dict[str, dict[str, object]] = {
        model: fallback.to_json()
        for model, fallback in _expanded_subscription_fallback_models(
            _stored_subscription_fallback_models(current),
            enabled_model_providers,
        ).items()
    }
    legacy_updates: dict[str, dict[str, object] | None] = {}
    model_updates: dict[str, dict[str, object] | None] = {}
    supported = ", ".join(SUBSCRIPTION_FALLBACK_PROVIDERS)
    for raw_key, raw in value.items():
        if not isinstance(raw_key, str) or not raw_key.strip():
            raise ValueError("Subscription fallback model keys must be model IDs.")
        key = raw_key.strip()
        if "/" not in key:
            provider = normalize_provider_name(key)
            if provider not in SUBSCRIPTION_FALLBACK_PROVIDERS:
                raise ValueError(
                    f"Subscription fallback models are supported for {supported}; "
                    f"{raw_key!r} is not."
                )
            if raw is None:
                legacy_updates[provider] = None
                continue
            legacy_updates[provider] = _raw_subscription_fallback_entry(
                raw,
                catalog_model_ids=catalog_model_ids,
                label=provider_label(provider),
            )
            continue
        if key not in catalog_model_ids:
            raise ValueError(f"Unsupported routing model {key!r}.")
        # A model can be removed or moved off a subscription provider in the
        # same update that clears its previous fallback.
        if raw is None:
            model_updates[key] = None
            continue
        if key not in enabled_model_providers:
            raise ValueError(f"Subscription fallback {key!r} must be an enabled model.")
        source_provider = enabled_model_providers[key]
        if source_provider not in SUBSCRIPTION_FALLBACK_PROVIDERS:
            raise ValueError(
                f"Subscription fallbacks are supported for {supported}; "
                f"{key!r} is not served by one."
            )
        model_updates[key] = _raw_subscription_fallback_entry(
            raw,
            catalog_model_ids=catalog_model_ids,
            label=key,
        )
    for provider, entry in legacy_updates.items():
        matching = [
            model
            for model, model_provider in enabled_model_providers.items()
            if model_provider == provider
        ]
        if entry is None:
            for model in matching:
                requested.pop(model, None)
            continue
        for model in matching:
            requested[model] = entry
    for source_model, entry in model_updates.items():
        if entry is None:
            requested.pop(source_model, None)
            continue
        requested[source_model] = entry
    return {
        model: entry
        for model, entry in requested.items()
        if model in enabled_model_providers
    }


async def _normalize_subscription_fallback_models(
    session: AsyncSession,
    value: object,
    *,
    organization_id: str,
    catalog_model_ids: frozenset[str],
    enabled_model_providers: Mapping[str, str],
    current: object = None,
) -> tuple[dict[str, SubscriptionFallback], dict[str, RouterModelExecutionConfig]]:
    """Validate fallbacks and return them with their execution configs.

    Keys are source model IDs. Legacy provider keys expand onto every enabled
    model served by that subscription. A fallback need not be an enabled model;
    its execution provider joins the router's credentialed providers so the
    router holds a key for it.
    """
    if value is None:
        stored = _expanded_subscription_fallback_models(
            _stored_subscription_fallback_models(current),
            enabled_model_providers,
        )
        if not stored:
            return {}, {}
        configs = await router_model_execution_configs(
            session,
            tuple(dict.fromkeys(fallback.model for fallback in stored.values())),
            organization_id=organization_id,
            model_providers=_fallback_provider_bindings(stored),
        )
        return stored, configs
    if not isinstance(value, dict):
        raise ValueError(
            "Subscription fallback models must be an object keyed by model ID."
        )
    requested = _collect_subscription_fallback_requests(
        value,
        catalog_model_ids=catalog_model_ids,
        enabled_model_providers=enabled_model_providers,
        current=current,
    )
    if not requested:
        return {}, {}

    models = tuple(dict.fromkeys(str(entry["model"]) for entry in requested.values()))
    explicit_bindings: dict[str, str] = {}
    for entry in requested.values():
        execution_provider = entry.get("provider")
        if execution_provider is None:
            continue
        if not isinstance(execution_provider, str) or not execution_provider.strip():
            raise ValueError("Subscription fallback provider must be a provider name.")
        model = str(entry["model"])
        normalized_provider = normalize_provider_name(execution_provider)
        bound = explicit_bindings.get(model)
        if bound is not None and bound != normalized_provider:
            raise ValueError(
                f"Subscription fallback model {model!r} must use one execution "
                "provider across subscriptions."
            )
        explicit_bindings[model] = normalized_provider
    default_bindings = await normalize_model_provider_bindings(
        session,
        models,
        organization_id=organization_id,
        model_providers=None,
    )
    bindings = await normalize_model_provider_bindings(
        session,
        models,
        organization_id=organization_id,
        model_providers={**default_bindings, **explicit_bindings},
    )
    configs = await router_model_execution_configs(
        session,
        models,
        organization_id=organization_id,
        model_providers=bindings,
    )
    normalized: dict[str, SubscriptionFallback] = {}
    for source_model, entry in requested.items():
        model = str(entry["model"])
        config = configs.get(model)
        if config is None:
            raise ValueError(f"Unsupported routing model {model!r}.")
        source_provider = enabled_model_providers[source_model]
        if config.provider == source_provider:
            raise ValueError(
                f"Subscription fallback model for {provider_label(source_provider)} "
                f"must be served by a different provider than the subscription; "
                f"{model!r} is not."
            )
        raw_level = entry.get("thinking_level")
        supported = config.supported_thinking_levels
        if raw_level is None:
            thinking_level = config.default_thinking_level or (
                supported[0] if supported else REASONING_EFFORT_VALUES[0]
            )
        else:
            if not isinstance(raw_level, str):
                raise ValueError(
                    f"Thinking level for subscription fallback {model!r} must be a string."
                )
            thinking_level = raw_level.strip().lower()
            if thinking_level not in REASONING_EFFORT_VALUES or (
                supported is not None and thinking_level not in supported
            ):
                raise ValueError(
                    f"Thinking level {raw_level!r} is not supported by router model "
                    f"{model!r}."
                )
        fast_mode = entry.get("fast_mode", False)
        if not isinstance(fast_mode, bool):
            raise ValueError(
                f"Fast Mode for subscription fallback {model!r} must be a boolean."
            )
        if fast_mode and not (config.supports_fast_mode and config.fast_mode_cost):
            raise ValueError(f"Router model {model!r} does not support Fast Mode.")
        normalized[source_model] = SubscriptionFallback(
            model=model,
            provider=config.provider,
            thinking_level=thinking_level,
            fast_mode=fast_mode,
        )
    return normalized, configs


async def _swap_subscription_fallbacks(
    session: AsyncSession,
    *,
    organization_id: str,
    routable_models: tuple[str, ...],
    model_configs: dict[str, RouterModelExecutionConfig],
    exhausted_providers: list[str],
    fallback_models: dict[str, SubscriptionFallback],
) -> tuple[
    tuple[str, ...],
    dict[str, RouterModelExecutionConfig],
    tuple[SubscriptionFallback, ...],
]:
    """Replace each exhausted model with its configured fallback, or drop it."""
    exhausted = set(exhausted_providers)
    kept = tuple(
        model
        for model in routable_models
        if model_configs[model].provider not in exhausted
    )
    added_by_model: dict[str, SubscriptionFallback] = {}
    for source_model in routable_models:
        if model_configs[source_model].provider not in exhausted:
            continue
        fallback = fallback_models.get(source_model)
        if fallback is not None and fallback.model not in kept:
            added_by_model[fallback.model] = fallback
    added = tuple(added_by_model.values())
    fallback_configs = await router_model_execution_configs(
        session,
        tuple(fallback.model for fallback in added),
        organization_id=organization_id,
        model_providers={fallback.model: fallback.provider for fallback in added},
    )
    added = tuple(fallback for fallback in added if fallback.model in fallback_configs)
    swapped = kept + tuple(fallback.model for fallback in added)
    return (
        swapped,
        {
            model: model_configs.get(model) or fallback_configs[model]
            for model in swapped
        },
        added,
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


def _normalize_client_key(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = value.strip()
    if not normalized:
        raise ValueError("Router client key must be non-empty when provided.")
    return normalized


def _is_router_client_key_conflict(exc: IntegrityError) -> bool:
    message = str(exc.orig).lower()
    return "uq_model_routers_active_client_key_per_organization" in message or (
        "model_routers.organization_id, model_routers.client_key" in message
        and "unique" in message
    )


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
        else (current_strategy or ROUTING_STRATEGY_DARI)
    )
    if strategy != ROUTING_STRATEGY_CUSTOM and custom_config is not None:
        raise ValueError(
            "custom_config is only supported when routing_strategy is 'custom'."
        )
    if strategy == ROUTING_STRATEGY_DARI:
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
        raise ValueError("Routing strategy must be 'dari' or 'custom'.")
    normalized = value.strip().lower()
    if normalized not in SUPPORTED_ROUTING_STRATEGIES:
        raise ValueError("Routing strategy must be 'dari' or 'custom'.")
    return normalized


def _normalize_routing_selector(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("Routing selector must be 'dari' or 'jev'.")
    normalized = value.strip().lower()
    if normalized not in SUPPORTED_ROUTING_SELECTORS:
        raise ValueError("Routing selector must be 'dari' or 'jev'.")
    return normalized


def _resolve_routing_selector(
    *,
    routing_selector: str | None,
    current_selector: str | None,
    strategy: str,
    lease_context_enabled: bool,
) -> str:
    selector = (
        _normalize_routing_selector(routing_selector)
        if routing_selector is not None
        else (current_selector or ROUTING_SELECTOR_DARI)
    )
    if strategy != ROUTING_STRATEGY_DARI:
        if routing_selector is not None and selector == ROUTING_SELECTOR_JEV:
            raise ValueError(
                "routing_selector jev is only supported when routing_strategy is dari."
            )
        # Custom routers serve no Jev selector; drop a carried-over one.
        return ROUTING_SELECTOR_DARI
    if selector == ROUTING_SELECTOR_JEV and not lease_context_enabled:
        raise ValueError("The Jev selector requires lease context.")
    return selector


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
) -> dict[str, routing_credentials.ProviderKeySource]:
    if provider_key_sources is None:
        return {}
    normalized: dict[str, routing_credentials.ProviderKeySource] = {}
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
