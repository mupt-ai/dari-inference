"""Contracts for org-scoped Dari routers."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from .reasoning_api import ReasoningEffort


ProviderKeySource = Literal["user", "managed"]
ProviderKeys = dict[str, str]
ProviderCredentialIds = dict[str, str]
ProviderKeySources = dict[str, ProviderKeySource]
RoutingSourceProtocol = Literal["openai_chat", "openai_responses"]
RoutingRequestKind = Literal["user_message", "tool_continuation", "other"]
ROUTER_EVAL_IMPORTS_MAX_COUNT = 10
ROUTER_ENABLED_MODELS_MAX_COUNT = 100
ROUTER_PRIMARY_RETRIES_DEFAULT = 1
ROUTER_PRIMARY_RETRIES_MAX = 5
ROUTING_PREFIX_HASHES_MAX_COUNT = 200
RoutingPrefixHash = Annotated[
    str,
    StringConstraints(pattern=r"^[0-9a-f]{64}$"),
]
RoutingRequestStatus = Literal[
    "completed",
    "provider_error",
    "selector_error",
    "aborted",
]
RoutingStrategy = Literal["slm", "custom"]
ROUTER_CUSTOM_RULES_MAX_COUNT = 20
ROUTER_CUSTOM_RULE_WHEN_MAX_LENGTH = 500


class RouterCustomRuleBody(BaseModel):
    """One user-authored routing rule and its model/thinking-level target."""

    model_config = ConfigDict(extra="forbid")

    when: str = Field(min_length=1, max_length=ROUTER_CUSTOM_RULE_WHEN_MAX_LENGTH)
    use: str = Field(min_length=1)
    # Null selects the thinking level automatically at request time.
    thinking_level: ReasoningEffort | None = None


class RouterCustomConfigBody(BaseModel):
    """User-authored rule list for custom routing."""

    model_config = ConfigDict(extra="forbid")

    rules: list[RouterCustomRuleBody] = Field(
        min_length=1, max_length=ROUTER_CUSTOM_RULES_MAX_COUNT
    )
    default: str | None = None
    default_thinking_level: ReasoningEffort | None = None

    @model_validator(mode="after")
    def validate_default_target(self) -> RouterCustomConfigBody:
        if self.default is None and self.default_thinking_level is not None:
            raise ValueError(
                "custom_config.default is required when default_thinking_level is set."
            )
        return self


class ProviderCredentialSelectionMixin(BaseModel):
    """Reject ambiguous direct-key and saved-credential updates."""

    provider_keys: ProviderKeys = Field(default_factory=dict)
    provider_credential_ids: ProviderCredentialIds = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_provider_credential_selection(
        self,
    ) -> ProviderCredentialSelectionMixin:
        key_providers = {
            provider.strip().lower()
            for provider, value in self.provider_keys.items()
            if value.strip()
        }
        credential_providers = {
            provider.strip().lower() for provider in self.provider_credential_ids
        }
        duplicate_providers = key_providers & credential_providers
        if duplicate_providers:
            provider = sorted(duplicate_providers)[0]
            raise ValueError(
                f"Choose an existing credential or enter a new key for {provider}, not both."
            )
        return self


class CreateRouterPayload(ProviderCredentialSelectionMixin):
    """Create one model router."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    enabled_models: list[str] = Field(
        min_length=1, max_length=ROUTER_ENABLED_MODELS_MAX_COUNT
    )
    provider_key_sources: ProviderKeySources | None = None
    eval_ids: list[str] = Field(
        default_factory=list,
        max_length=ROUTER_EVAL_IMPORTS_MAX_COUNT,
    )
    routing_strategy: RoutingStrategy = "slm"
    custom_config: RouterCustomConfigBody | None = None
    model_thinking_levels: dict[str, list[ReasoningEffort]] | None = None
    fast_models: list[str] = Field(default_factory=list)
    speculative_routing: bool = True
    primary_retries: int = Field(
        default=ROUTER_PRIMARY_RETRIES_DEFAULT,
        ge=0,
        le=ROUTER_PRIMARY_RETRIES_MAX,
    )
    model_fallback_enabled: bool = True
    fallback_requires_different_provider: bool = True
    personal_oauth_enabled: bool = True
    personal_oauth_fallback_enabled: bool = True


class UpdateRouterPayload(ProviderCredentialSelectionMixin):
    """Update one model router."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    enabled_models: list[str] = Field(
        min_length=1, max_length=ROUTER_ENABLED_MODELS_MAX_COUNT
    )
    provider_key_sources: ProviderKeySources | None = None
    eval_ids: list[str] | None = Field(
        default=None,
        max_length=ROUTER_EVAL_IMPORTS_MAX_COUNT,
    )
    routing_strategy: RoutingStrategy | None = None
    custom_config: RouterCustomConfigBody | None = None
    model_thinking_levels: dict[str, list[ReasoningEffort]] | None = None
    fast_models: list[str] | None = None
    speculative_routing: bool | None = None
    primary_retries: int | None = Field(
        default=None,
        ge=0,
        le=ROUTER_PRIMARY_RETRIES_MAX,
    )
    model_fallback_enabled: bool | None = None
    fallback_requires_different_provider: bool | None = None
    personal_oauth_enabled: bool | None = None
    personal_oauth_fallback_enabled: bool | None = None


class RouterModelCostResponseBody(BaseModel):
    """Per-token-unit router model cost metadata.

    Null cached rates mean the provider publishes none: cached prompt tokens
    bill at the input rate (ADR-001 in dari-backend/docs/adr).
    """

    input: float
    output: float
    cached_input: float | None = None
    cache_write: float | None = None


class RouterModelResponseBody(BaseModel):
    """One model available for router selection."""

    id: str
    provider: str
    display_name: str
    cost: RouterModelCostResponseBody
    provider_label: str | None = None
    native_model_id: str | None = None
    base_url: str | None = None
    credential_id: str | None = None
    api: str | None = None
    context_window: int | None = None
    supported_thinking_levels: list[ReasoningEffort] | None = None
    default_thinking_level: ReasoningEffort | None = None
    average_output_tokens: dict[ReasoningEffort, int] | None = None
    supports_managed_key: bool = True
    supports_fast_mode: bool = False
    fast_mode_cost: RouterModelCostResponseBody | None = None
    custom: bool = False


class RouterModelGroupResponseBody(BaseModel):
    """One provider group in the router model catalog."""

    provider: str
    provider_label: str
    models: list[RouterModelResponseBody]
    supports_managed_key: bool = True
    custom: bool = False

    @classmethod
    def from_group(cls, group: Any) -> RouterModelGroupResponseBody:
        return cls(
            provider=group.provider,
            provider_label=group.provider_label,
            supports_managed_key=group.supports_managed_key,
            custom=group.custom,
            models=[
                RouterModelResponseBody.model_validate(model, from_attributes=True)
                for model in group.models
            ],
        )


class RouterModelCatalogResponseBody(BaseModel):
    """Models available for router selection."""

    groups: list[RouterModelGroupResponseBody]

    @classmethod
    def from_groups(cls, groups: Any) -> RouterModelCatalogResponseBody:
        return cls(
            groups=[RouterModelGroupResponseBody.from_group(group) for group in groups]
        )


class CreateCustomRouterModelPayload(BaseModel):
    """Create or update one org-owned OpenAI-compatible router model."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=240)
    provider: str = Field(min_length=1, max_length=120)
    provider_label: str | None = Field(default=None, max_length=120)
    display_name: str = Field(min_length=1, max_length=240)
    native_model_id: str = Field(min_length=1, max_length=240)
    base_url: str = Field(min_length=1, max_length=1000)
    credential_id: str = Field(min_length=1, max_length=255)
    context_window: int = Field(gt=0)
    supported_thinking_levels: list[ReasoningEffort] | None = None
    cost: RouterModelCostResponseBody


class RouterEvalSummaryResponseBody(BaseModel):
    """One eval scorecard imported into a router response."""

    id: str
    name: str
    description: str | None
    min_score: float
    max_score: float
    row_count: int


class RouterResponseBody(BaseModel):
    """Public summary for one model router."""

    id: str
    name: str
    enabled_models: list[str]
    providers: list[str]
    provider_key_sources: ProviderKeySources
    provider_credential_ids: ProviderCredentialIds
    zdr: bool
    speculative_routing: bool
    primary_retries: int
    model_fallback_enabled: bool
    fallback_requires_different_provider: bool
    personal_oauth_enabled: bool
    personal_oauth_fallback_enabled: bool
    evals: list[RouterEvalSummaryResponseBody]
    routing_strategy: RoutingStrategy
    custom_config: RouterCustomConfigBody | None
    model_thinking_levels: dict[str, list[ReasoningEffort]]
    fast_models: list[str]
    created_by_user_id: str
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None


class RoutersResponseBody(BaseModel):
    """List of model routers for one organization."""

    routers: list[RouterResponseBody]


class RouterRequestUsageResponseBody(BaseModel):
    """Token and cost usage persisted for one routing request step."""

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


class RouterRequestSelectorResponseBody(BaseModel):
    """Selector-model metadata for one routed request."""

    model: str | None
    candidate_models: Any | None
    evals: Any | None
    cost_estimates: Any | None
    previous_model: str | None
    reason: str | None
    usage: RouterRequestUsageResponseBody | None


class RouterRequestProviderResponseBody(BaseModel):
    """Provider-call metadata for one routed request."""

    stop_reason: str | None
    usage: RouterRequestUsageResponseBody | None


class RouterRequestStoredContentResponseBody(BaseModel):
    """Whether non-public payload blobs were stored for diagnostics."""

    client_request: bool
    client_response: bool
    selector_prompt: bool
    selector_output: bool


class RouterRequestResponseBody(BaseModel):
    """Safe public metadata for one routed request."""

    id: str
    request_id: str
    client_request_id: str | None
    api_key_id: str | None
    attributed_user_id: str | None
    routing_strategy: RoutingStrategy
    prefix_match_depth: int | None
    prefix_warm_tokens: int | None
    stream: bool
    zdr: bool
    status: RoutingRequestStatus
    error_code: str | None
    error_message: str | None
    message_count: int
    has_tools: bool
    request_metadata: dict[str, Any]
    selected_model: str | None
    selected_reasoning_effort: ReasoningEffort | None
    selected_provider: str | None
    provider_key_source: ProviderKeySource | None
    selector: RouterRequestSelectorResponseBody | None
    decision_details: dict[str, Any]
    provider: RouterRequestProviderResponseBody | None
    stored_content: RouterRequestStoredContentResponseBody
    # API path of the raw client request payload forwarded to the model, when
    # a payload blob was stored. Populated by the view, not the summary.
    client_request_url: str | None = None
    selector_latency_ms: int | None
    provider_latency_ms: int | None
    total_latency_ms: int | None
    received_at: datetime
    completed_at: datetime | None
    created_at: datetime


class RouterRequestsResponseBody(BaseModel):
    """Paginated router request history."""

    requests: list[RouterRequestResponseBody]
    limit: int
    offset: int
    next_offset: int | None


class RoutingActivitySummaryResponseBody(BaseModel):
    """Organization-wide provider usage for the selected activity filters."""

    messages_sent: int
    model_steps: int
    provider_input_tokens: int
    provider_cache_read_tokens: int
    provider_cache_write_tokens: int
    provider_output_tokens: int
    provider_total_tokens: int
    provider_spend_usd: str | None
    priced_model_steps: int
    unpriced_model_steps: int
    predicted_warm_requests: int
    predicted_warm_without_cache_read: int


class RoutingActivitySeriesPointResponseBody(BaseModel):
    """One model segment within one activity time bucket."""

    bucket_start: datetime
    model: str
    provider: str | None
    messages_sent: int
    model_steps: int
    provider_input_tokens: int
    provider_cache_read_tokens: int
    provider_cache_write_tokens: int
    provider_output_tokens: int
    provider_total_tokens: int
    provider_spend_usd: str | None
    priced_model_steps: int
    unpriced_model_steps: int


class RoutingActivityModelMixResponseBody(BaseModel):
    """Model-step volume for one selected downstream model."""

    model: str
    provider: str | None
    model_steps: int


class RoutingActivityTopApiKeyResponseBody(BaseModel):
    """One API key ranked within the current activity filters."""

    api_key_id: str | None
    label: str
    key_prefix: str | None
    assigned_user_id: str | None
    assigned_user_name: str | None
    messages_sent: int
    model_steps: int
    provider_total_tokens: int
    provider_spend_usd: str | None
    priced_model_steps: int
    unpriced_model_steps: int
    latest_at: datetime


class RoutingActivityRouterOptionResponseBody(BaseModel):
    id: str
    name: str


class RoutingActivityApiKeyOptionResponseBody(BaseModel):
    id: str
    label: str
    key_prefix: str
    assigned_user_id: str | None
    assigned_user_name: str | None


class RoutingActivityUserOptionResponseBody(BaseModel):
    id: str
    name: str
    email: str


class RoutingActivityModelOptionResponseBody(BaseModel):
    id: str
    providers: list[str]


class RoutingActivityFilterOptionsResponseBody(BaseModel):
    routers: list[RoutingActivityRouterOptionResponseBody]
    api_keys: list[RoutingActivityApiKeyOptionResponseBody]
    users: list[RoutingActivityUserOptionResponseBody]
    models: list[RoutingActivityModelOptionResponseBody]
    providers: list[str]


class RoutingActivityOverviewResponseBody(BaseModel):
    """Overview aggregates for organization Chat Completions activity."""

    from_at: datetime
    to_at: datetime
    bucket_seconds: int
    summary: RoutingActivitySummaryResponseBody
    series: list[RoutingActivitySeriesPointResponseBody]
    model_mix: list[RoutingActivityModelMixResponseBody]
    top_api_keys: list[RoutingActivityTopApiKeyResponseBody]
    filter_options: RoutingActivityFilterOptionsResponseBody


class ResolveRouterPayload(BaseModel):
    """Internal request to resolve a router for external or agent-runtime use."""

    model_config = ConfigDict(extra="forbid")

    api_key: str | None = None
    organization_id: str | None = None
    user_id: str | None = None
    prefix_hashes: list[RoutingPrefixHash] | None = Field(
        default=None,
        max_length=ROUTING_PREFIX_HASHES_MAX_COUNT,
    )
    include_public_eval_catalog: bool = False

    @model_validator(mode="after")
    def validate_user_identity(self) -> ResolveRouterPayload:
        if self.user_id is not None and self.organization_id is None:
            raise ValueError("user_id requires organization_id.")
        return self


class ResolveRouterEvalScoreBody(BaseModel):
    """One imported eval score row visible to the routing runtime."""

    model_id: str
    score: float
    notes: str | None
    thinking_level: ReasoningEffort | None = None


class ResolveRouterEvalBody(BaseModel):
    """One imported eval scorecard visible to the routing runtime."""

    id: str
    name: str
    description: str | None
    min_score: float
    max_score: float
    scores: list[ResolveRouterEvalScoreBody]


class ResolvePublicEvalCatalogScoreBody(BaseModel):
    """One active public benchmark score mapped to an enabled model."""

    model_id: str
    score: float
    notes: str | None
    thinking_level: ReasoningEffort | None = None
    source_row_name: str | None = None
    source_date: str | None = None
    last_synced_at: str | None = None
    sample_count: int | None = None


class ResolvePublicEvalCatalogCardBody(BaseModel):
    """One enabled public benchmark available for training permutations."""

    id: str
    name: str
    description: str
    min_score: float
    max_score: float
    source_id: str
    source_name: str
    source_url: str
    harness: str
    updated_at: datetime | None = None
    scores: list[ResolvePublicEvalCatalogScoreBody]


class ResolveRouterModelConfigBody(BaseModel):
    """Execution metadata for one enabled model visible to the routing runtime."""

    provider: str
    native_model_id: str
    api: str
    base_url: str | None = None
    context_window: int | None = None
    supported_thinking_levels: list[ReasoningEffort] | None = None
    default_thinking_level: ReasoningEffort | None = None
    average_output_tokens: dict[ReasoningEffort, int] | None = None
    cost: RouterModelCostResponseBody
    supports_managed_key: bool = True
    fast_mode: bool = False
    fast_mode_cost: RouterModelCostResponseBody | None = None


class ResolveRouterPrefixHitBody(BaseModel):
    """One fresh stored conversation-prefix entry matching a resolve lookup."""

    hash: RoutingPrefixHash
    conversation_id: str
    model: str
    next_model: str | None = None
    next_reasoning_effort: ReasoningEffort | None = None
    message_depth: int
    block_depth: int
    prompt_tokens: int
    input_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    tool_choice_fp: str
    response_format_fp: str
    # Effective reasoning bucket the entry was written under ("off" groups
    # omitted/off payloads); None on entries stored before buckets existed.
    reasoning_bucket: str | None = None
    reason: str | None
    updated_at: datetime


class ResolveRouterResponseBody(BaseModel):
    """Internal response containing router config and decrypted provider keys."""

    organization_id: str
    api_key_id: str | None
    attributed_user_id: str | None
    enabled_models: list[str]
    provider_keys: ProviderKeys
    provider_key_sources: ProviderKeySources
    zdr: bool = False
    speculative_routing: bool = True
    primary_retries: int = ROUTER_PRIMARY_RETRIES_DEFAULT
    model_fallback_enabled: bool = True
    fallback_requires_different_provider: bool = True
    evals: list[ResolveRouterEvalBody]
    public_eval_catalog: list[ResolvePublicEvalCatalogCardBody] | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )
    prefix_hits: list[ResolveRouterPrefixHitBody] = Field(default_factory=list)
    routing_strategy: RoutingStrategy = "slm"
    custom_config: RouterCustomConfigBody | None = None
    model_thinking_levels: dict[str, list[ReasoningEffort]] = Field(
        default_factory=dict
    )
    fast_models: list[str] = Field(default_factory=list)
    model_prices: dict[str, RouterModelCostResponseBody] = Field(default_factory=dict)
    model_configs: dict[str, ResolveRouterModelConfigBody] = Field(default_factory=dict)
    credit_exhausted: bool = False


class RoutingUsageIngest(BaseModel):
    """Token and cost usage reported for one routing LLM call."""

    model_config = ConfigDict(extra="forbid")

    input_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    input_cost_usd: Decimal | None = None
    cache_read_cost_usd: Decimal | None = None
    cache_write_cost_usd: Decimal | None = None
    output_cost_usd: Decimal | None = None
    total_cost_usd: Decimal | None = None
    pricing_known: bool


class RoutingSelectorIngestEval(BaseModel):
    """Snapshot of one eval scorecard shown to the selector."""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str


class RoutingSelectorCandidateIngest(BaseModel):
    """One model/thinking-level pair considered by the selector."""

    model_config = ConfigDict(extra="forbid")

    model: str
    thinking_level: ReasoningEffort


class RoutingSelectorIngest(BaseModel):
    """The selector-model invocation for one routing request.

    The selected model and the selector latency live on the top-level payload
    (selected_model/selector_latency_ms); this object carries the selector
    call's own inputs and outputs.
    """

    model_config = ConfigDict(extra="forbid")

    selector_model: str
    # Accept model-only entries while older routing revisions drain.
    candidate_models: list[str | RoutingSelectorCandidateIngest]
    evals: list[RoutingSelectorIngestEval] = Field(default_factory=list)
    cost_estimates: list[dict[str, object]] | None = None
    previous_model: str | None = None
    reason: str | None = None
    prompt_json: str | None = None
    output_text: str | None = None
    usage: RoutingUsageIngest | None = None


class RoutingProviderCallIngest(BaseModel):
    """The provider execution for one routing request.

    The selected model/provider/key source and the call latency live on the
    top-level payload (they apply to failed requests with no provider call
    too); this object carries only the call's own outcome.
    """

    model_config = ConfigDict(extra="forbid")

    stop_reason: str | None = None
    usage: RoutingUsageIngest | None = None


class RoutingPrefixEntryIngest(BaseModel):
    """The new conversation-prefix entry produced by one served turn."""

    model_config = ConfigDict(extra="forbid")

    prefix_hash: RoutingPrefixHash
    conversation_id: str
    model: str
    next_model: str | None = None
    next_reasoning_effort: ReasoningEffort | None = None
    message_depth: int
    block_depth: int
    input_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    prompt_tokens: int
    tool_choice_fp: str
    response_format_fp: str
    # Effective reasoning bucket the serving request ran with ("off" groups
    # omitted/off payloads). Effort-keyed provider caches partition by this.
    reasoning_bucket: str | None = None
    reason: str | None = None


class RoutingRequestIngestPayload(BaseModel):
    """Internal fire-and-forget report of one served routing request."""

    model_config = ConfigDict(extra="forbid")

    request_id: str = Field(min_length=1, max_length=200)
    client_request_id: str | None = Field(default=None, max_length=200)
    organization_id: str
    router_id: str
    api_key_id: str | None
    attributed_user_id: str | None
    source_protocol: RoutingSourceProtocol | None = None
    request_kind: RoutingRequestKind | None = None
    # received_at stamps prefix-entry freshness, so an ambiguous (naive)
    # timestamp would silently skew the cache-warmth window; require offsets.
    received_at: AwareDatetime
    completed_at: AwareDatetime | None = None
    stream: bool
    zdr: bool
    status: RoutingRequestStatus
    error_code: str | None = None
    error_message: str | None = None
    conversation_id: str | None = None
    prefix_match_depth: int | None = None
    prefix_warm_tokens: int | None = None
    message_count: int
    has_tools: bool
    # Accepted but never stored while pre-removal routing revisions drain.
    legacy_routing_instructions_present: bool | None = Field(
        default=None,
        validation_alias="instructions_present",
        exclude=True,
    )
    request_metadata: dict[str, object] | None = None
    selected_model: str | None = None
    selected_provider: str | None = None
    provider_key_source: ProviderKeySource | None = None
    selector_latency_ms: int | None = None
    provider_latency_ms: int | None = None
    total_latency_ms: int | None = None
    client_request_json: str | None = None
    client_response_json: str | None = None
    selector: RoutingSelectorIngest | None = None
    decision_details: dict[str, object] | None = None
    provider_call: RoutingProviderCallIngest | None = None
    prefix_entry: RoutingPrefixEntryIngest | None = None
    touched_prefix_hash: RoutingPrefixHash | None = None

    @model_validator(mode="after")
    def validate_request_attribution(self) -> RoutingRequestIngestPayload:
        if self.attributed_user_id is not None and self.api_key_id is None:
            raise ValueError("api_key_id is required when attributed_user_id is set.")
        return self


class RoutingRequestIngestResponseBody(BaseModel):
    """Acknowledgement for one ingested routing request."""

    id: str


class RecordRoutingUsagePayload(BaseModel):
    """Internal request to bill one managed-key routed LLM call to an org."""

    model_config = ConfigDict(extra="forbid")

    organization_id: str = Field(min_length=1)
    router_id: str = Field(min_length=1)
    provider: Literal["fireworks", "openai", "anthropic"]
    model: str = Field(min_length=1)
    provider_request_id: str = Field(min_length=1)
    input_tokens: int = Field(ge=0)
    cached_input_tokens: int = Field(ge=0, default=0)
    output_tokens: int = Field(ge=0)
    input_cost_usd: Decimal | None = None
    cached_input_cost_usd: Decimal | None = None
    output_cost_usd: Decimal | None = None
    total_cost_usd: Decimal = Field(ge=0)
    started_at: datetime
    ended_at: datetime


class RecordRoutingUsageResponseBody(BaseModel):
    """Internal response after recording one routed LLM call."""

    event_id: str
