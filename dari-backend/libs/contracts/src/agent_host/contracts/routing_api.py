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
    ValidationInfo,
    field_validator,
    model_validator,
)

from .credentials import SubscriptionOAuthProvider
from .link_api import LinkPinBody
from .reasoning_api import ReasoningEffort
from .routing_billing_api import (
    ResolvedProviderKeySource,
    ResolvedProviderKeySources,
    RoutingBillingProviderAttemptPayload,
    RoutingBillingTerminalOutcome,
    validate_routing_billing_provider_attempt_sequence,
)
from .routing_observability_api import sanitize_routing_request_metadata


ClientHarness = Literal["claude_code", "muse_code"]
# Coding agents `dari` launches; each uses its assigned router or the default.
CodingAgent = Literal[
    "claude_code", "codex", "muse_code", "opencode", "pi", "openclaw", "hermes"
]
# "subscription" is accepted only for providers a personal subscription alone
# serves (OpenCode Go), so router summaries round-trip.
ProviderKeySource = Literal["user", "managed", "subscription"]
ProviderKeys = dict[str, str]
ProviderCredentialIds = dict[str, str]
ProviderKeySources = dict[str, ProviderKeySource]
RoutingSourceProtocol = Literal[
    "openai_chat",
    "openai_responses",
    "anthropic_messages",
]
RoutingRequestKind = Literal["user_message", "tool_continuation", "other"]
RoutingRequestBlobFormat = Literal[
    "chat_projection_v1",
    "interaction_request_v1",
]
RoutingToolSkillEventType = Literal["tool_call", "skill_use", "skill_load"]
RoutingSkillEvidenceSource = Literal[
    "skill_content_injection",
    "skill_command_expansion",
    "skill_tool_activation",
    "skill_file_read",
]
RoutingToolSkillEvidenceSource = Literal[
    "model_tool_call",
    "skill_content_injection",
    "skill_command_expansion",
    "skill_tool_activation",
    "skill_file_read",
]
RoutingToolSkillMode = Literal["tools", "skills"]
ROUTER_ENABLED_MODELS_MAX_COUNT = 100
ROUTER_PRIMARY_RETRIES_DEFAULT = 1
ROUTER_PRIMARY_RETRIES_MAX = 5
DEFAULT_ROUTER_ALIAS = "default"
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
RoutingStrategy = Literal["dari", "custom"]
ROUTER_CUSTOM_RULES_MAX_COUNT = 20
ROUTER_CUSTOM_RULE_WHEN_MAX_LENGTH = 500


class RouterCustomRuleBody(BaseModel):
    """One user-authored routing rule and its model/thinking-level target."""

    model_config = ConfigDict(extra="forbid")

    when: str = Field(min_length=1, max_length=ROUTER_CUSTOM_RULE_WHEN_MAX_LENGTH)
    use: str = Field(min_length=1)
    # Null selects the thinking level automatically at request time.
    thinking_level: ReasoningEffort | None = None


class RouterRoleModelsBody(BaseModel):
    """Fixed models for agent roles; null routes that role.

    A fixed role is served its model without routing. Subagents include
    workflow agents; background requests never use these.
    """

    model_config = ConfigDict(extra="forbid")

    main: str | None = None
    subagent: str | None = None


class RouterRolePromptsBody(BaseModel):
    """Text appended to the end of each agent role's system prompt; null adds none."""

    model_config = ConfigDict(extra="forbid")

    main: str | None = Field(default=None, max_length=4000)
    subagent: str | None = Field(default=None, max_length=4000)


class RouterCustomConfigBody(BaseModel):
    """User-authored rule list for custom routing."""

    model_config = ConfigDict(extra="forbid")

    rules: list[RouterCustomRuleBody] = Field(
        min_length=1, max_length=ROUTER_CUSTOM_RULES_MAX_COUNT
    )
    # Ignored: a request no rule matches is routed among every enabled model.
    # Accepted only so released CLIs that still send it keep working.
    default: str | None = Field(default=None, deprecated=True, exclude=True)
    default_thinking_level: ReasoningEffort | None = Field(
        default=None, deprecated=True, exclude=True
    )


class AwsSigV4ProviderAuthBody(BaseModel):
    """Explicit per-router AWS credentials used to sign Bedrock requests."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["aws_sigv4"]
    access_key_id: str = Field(min_length=1, max_length=256)
    secret_access_key: str = Field(min_length=1, max_length=4096)
    session_token: str | None = Field(default=None, min_length=1, max_length=8192)
    region: str = Field(
        min_length=1,
        max_length=64,
        pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)+-[0-9]+$",
    )

    @field_validator(
        "access_key_id",
        "secret_access_key",
        "session_token",
        "region",
        mode="before",
    )
    @classmethod
    def strip_aws_credential_fields(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class AwsSigV4ProviderAuthUpdateBody(BaseModel):
    """AWS credentials update; blank secrets retain stored values."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["aws_sigv4"]
    access_key_id: str = Field(default="", max_length=256)
    secret_access_key: str = Field(default="", max_length=4096)
    session_token: str | None = Field(default=None, min_length=1, max_length=8192)
    region: str = Field(
        min_length=1,
        max_length=64,
        pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)+-[0-9]+$",
    )

    @field_validator(
        "access_key_id",
        "secret_access_key",
        "session_token",
        "region",
        mode="before",
    )
    @classmethod
    def strip_aws_credential_fields(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def validate_secret_replacement(self) -> AwsSigV4ProviderAuthUpdateBody:
        replacing_credentials = bool(
            self.access_key_id or self.secret_access_key or self.session_token
        )
        if replacing_credentials and not (
            self.access_key_id and self.secret_access_key
        ):
            raise ValueError(
                "access_key_id and secret_access_key are both required when replacing AWS credentials."
            )
        return self


class AwsAssumeRoleProviderAuthBody(BaseModel):
    """Customer IAM role the routing runtime assumes before signing Bedrock requests."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["aws_assume_role"]
    role_arn: str = Field(min_length=1, max_length=2048)
    external_id: str = Field(min_length=1, max_length=1224)
    region: str = Field(
        min_length=1,
        max_length=64,
        pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)+-[0-9]+$",
    )


ResolvedProviderAuthBody = Annotated[
    AwsSigV4ProviderAuthBody | AwsAssumeRoleProviderAuthBody,
    Field(discriminator="type"),
]


class ProviderAuthSummaryBody(BaseModel):
    """Non-secret provider authentication metadata safe for public responses."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["aws_sigv4", "aws_assume_role"]
    region: str
    role_arn: str | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )


class ProviderCredentialSelectionMixin(BaseModel):
    """Reject ambiguous direct-key, saved-credential, and structured auth updates."""

    provider_keys: ProviderKeys = Field(default_factory=dict)
    provider_credential_ids: ProviderCredentialIds = Field(default_factory=dict)
    provider_auth: dict[str, AwsSigV4ProviderAuthBody] = Field(default_factory=dict)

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
        auth_providers = {provider.strip().lower() for provider in self.provider_auth}
        unsupported_auth_providers = auth_providers - {"amazon-bedrock"}
        if unsupported_auth_providers:
            provider = sorted(unsupported_auth_providers)[0]
            raise ValueError(
                f"Structured provider authentication is not supported for {provider}."
            )
        key_credential_duplicates = key_providers & credential_providers
        if key_credential_duplicates:
            provider = sorted(key_credential_duplicates)[0]
            raise ValueError(
                f"Choose an existing credential or enter a new key for {provider}, not both."
            )
        auth_duplicates = auth_providers & (key_providers | credential_providers)
        if auth_duplicates:
            provider = sorted(auth_duplicates)[0]
            raise ValueError(f"Choose exactly one credential method for {provider}.")
        return self


class CreateRouterPayload(ProviderCredentialSelectionMixin):
    """Create one model router."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    client_key: str | None = Field(
        default=None,
        min_length=1,
        max_length=120,
        pattern=r"^[a-z0-9]+(?:[._:-][a-z0-9]+)*$",
    )
    # Moves this coding agent onto the new router.
    coding_agent: CodingAgent | None = None
    enabled_models: list[str] = Field(
        min_length=1, max_length=ROUTER_ENABLED_MODELS_MAX_COUNT
    )
    model_providers: dict[str, str] | None = None
    provider_key_sources: ProviderKeySources | None = None
    # Ignored: Dari picks the relevant evals for each request. Accepted only so
    # released CLIs that still send it keep working.
    eval_ids: list[str] | None = Field(default=None, deprecated=True)
    routing_strategy: RoutingStrategy = "dari"
    custom_config: RouterCustomConfigBody | None = None
    role_models: RouterRoleModelsBody | None = None
    role_prompts: RouterRolePromptsBody | None = None
    model_thinking_levels: dict[str, list[ReasoningEffort]] | None = None
    model_output_token_overrides: dict[str, dict[ReasoningEffort, int]] | None = None
    fast_models: list[str] = Field(default_factory=list)
    speculative_routing: bool = True
    # Pins each session to the first routed turn's (model, reasoning effort).
    session_pinning: bool = False
    # Lets Codex compact context server-side with the provider's native
    # compaction; requests carrying compaction state route only to models
    # that support it.
    native_compaction: bool = False
    primary_retries: int = Field(
        default=ROUTER_PRIMARY_RETRIES_DEFAULT,
        ge=0,
        le=ROUTER_PRIMARY_RETRIES_MAX,
    )
    # Ignored: model fallback was removed. Accepted only so released CLIs that
    # still send it keep working.
    model_fallback_enabled: bool | None = Field(default=None, deprecated=True)
    fallback_requires_different_provider: bool | None = Field(
        default=None, deprecated=True
    )
    # Providers served by the attributed user's personal subscription. Their
    # provider key source is the API credential behind the subscription.
    subscription_providers: list[str] | None = None
    # Enabled models that keep running on that API credential while the
    # subscription is unavailable; the rest leave routing until it is back.
    subscription_api_fallback_models: list[str] | None = None
    # Enabled models of subscription providers that the subscription serves;
    # the providers' other models run on their API credential. Omitted:
    # every model of a subscription provider. A model enabled later is served
    # by the subscription until a list leaves it out.
    subscription_models: list[str] | None = None
    # Deprecated router-wide subscription switches, translated when the fields
    # above are omitted. Accepted only so released CLIs keep working.
    personal_oauth_enabled: bool | None = Field(default=None, deprecated=True)
    personal_oauth_fallback_enabled: bool | None = Field(default=None, deprecated=True)
    # Ignored: subscription replacement models were removed.
    subscription_fallback_models: dict[str, object] | None = Field(
        default=None, deprecated=True
    )
    eval_score_imputation: bool = True
    image_capability_filtering: bool = True
    allow_long_context: bool = False
    lease_context_enabled: bool = True
    # Sends request images to the routing policy instead of placeholders.
    # Off by default: it needs a deployed policy that accepts images and adds
    # image payload to every decision.
    selector_image_input_enabled: bool = True


class UpdateRouterPayload(ProviderCredentialSelectionMixin):
    """Update one model router."""

    model_config = ConfigDict(extra="forbid")

    provider_auth: dict[str, AwsSigV4ProviderAuthUpdateBody] = Field(
        default_factory=dict
    )
    name: str = Field(min_length=1, max_length=120)
    enabled_models: list[str] = Field(
        min_length=1, max_length=ROUTER_ENABLED_MODELS_MAX_COUNT
    )
    model_providers: dict[str, str] | None = None
    provider_key_sources: ProviderKeySources | None = None
    # Ignored: Dari picks the relevant evals for each request. Accepted only so
    # released CLIs that still send it keep working.
    eval_ids: list[str] | None = Field(default=None, deprecated=True)
    routing_strategy: RoutingStrategy | None = None
    custom_config: RouterCustomConfigBody | None = None
    # Replaces both roles when sent; omitted keeps them.
    role_models: RouterRoleModelsBody | None = None
    role_prompts: RouterRolePromptsBody | None = None
    model_thinking_levels: dict[str, list[ReasoningEffort]] | None = None
    model_output_token_overrides: dict[str, dict[ReasoningEffort, int]] | None = None
    fast_models: list[str] | None = None
    speculative_routing: bool | None = None
    session_pinning: bool | None = None
    native_compaction: bool | None = None
    primary_retries: int | None = Field(
        default=None,
        ge=0,
        le=ROUTER_PRIMARY_RETRIES_MAX,
    )
    # Ignored; see CreateRouterPayload.
    model_fallback_enabled: bool | None = Field(default=None, deprecated=True)
    fallback_requires_different_provider: bool | None = Field(
        default=None, deprecated=True
    )
    subscription_providers: list[str] | None = None
    subscription_api_fallback_models: list[str] | None = None
    # Omitted keeps the current choice; a list replaces it.
    subscription_models: list[str] | None = None
    # Deprecated; see CreateRouterPayload.
    personal_oauth_enabled: bool | None = Field(default=None, deprecated=True)
    personal_oauth_fallback_enabled: bool | None = Field(default=None, deprecated=True)
    subscription_fallback_models: dict[str, object] | None = Field(
        default=None, deprecated=True
    )
    eval_score_imputation: bool | None = None
    image_capability_filtering: bool | None = None
    allow_long_context: bool | None = None
    lease_context_enabled: bool | None = None
    selector_image_input_enabled: bool | None = None


class RouterModelCostTierBody(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    input_tokens_above: int = Field(ge=0)
    input: float = Field(ge=0)
    output: float = Field(ge=0)
    cached_input: float | None = Field(default=None, ge=0)
    cache_write: float | None = Field(default=None, ge=0)


class RouterModelCostResponseBody(BaseModel):
    """Per-token-unit router model cost metadata.

    Null cached rates mean the provider publishes none: cached prompt tokens
    bill at the input rate (ADR-001 in dari-backend/docs/adr).
    """

    input: float
    output: float
    cached_input: float | None = None
    cache_write: float | None = None
    tiers: list[RouterModelCostTierBody] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )


class RouterModelResponseBody(BaseModel):
    """One model available for router selection."""

    id: str
    provider: str
    display_name: str
    cost: RouterModelCostResponseBody
    default_provider: str | None = None
    deprecated: bool = False
    provider_label: str | None = None
    native_model_id: str | None = None
    base_url: str | None = None
    credential_id: str | None = None
    api: str | None = None
    context_window: int | None = None
    standard_context_limit: int | None = None
    max_output_tokens: int | None = None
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


class RouterModelSuggestionResponseBody(BaseModel):
    """One deploy-versioned recommended model set, shared by every client."""

    id: str
    label: str
    description: str
    model_ids: list[str]
    # Ordered model id -> recommended thinking levels.
    models: dict[str, list[ReasoningEffort]]


class RouterModelSuggestionsResponseBody(BaseModel):
    """Recommended router model sets for onboarding surfaces."""

    suggestions: list[RouterModelSuggestionResponseBody]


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


class RouterResponseBody(BaseModel):
    """Public summary for one model router."""

    id: str
    name: str
    client_key: str | None
    is_default: bool
    # Coding agents assigned to this router.
    coding_agents: list[CodingAgent]
    enabled_models: list[str]
    model_providers: dict[str, str]
    providers: list[str]
    provider_key_sources: ResolvedProviderKeySources
    provider_credential_ids: ProviderCredentialIds
    provider_auth: dict[str, ProviderAuthSummaryBody]
    zdr: bool
    speculative_routing: bool
    session_pinning: bool
    native_compaction: bool
    primary_retries: int
    subscription_providers: list[str]
    subscription_api_fallback_models: list[str]
    # Enabled models the subscription serves, resolved: when none were chosen,
    # every model of a subscription provider.
    subscription_models: list[str]
    # Deprecated: derived from the two fields above for released CLIs.
    personal_oauth_enabled: bool
    personal_oauth_fallback_enabled: bool
    eval_score_imputation: bool
    image_capability_filtering: bool
    allow_long_context: bool = False
    lease_context_enabled: bool
    selector_image_input_enabled: bool
    routing_strategy: RoutingStrategy
    custom_config: RouterCustomConfigBody | None
    role_models: RouterRoleModelsBody
    role_prompts: RouterRolePromptsBody
    model_thinking_levels: dict[str, list[ReasoningEffort]]
    model_output_token_overrides: dict[str, dict[ReasoningEffort, int]] = Field(
        default_factory=dict
    )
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
    provider_key_source: ResolvedProviderKeySource | None
    selector: RouterRequestSelectorResponseBody | None
    decision_details: dict[str, Any]
    provider: RouterRequestProviderResponseBody | None
    stored_content: RouterRequestStoredContentResponseBody
    client_request_format: RoutingRequestBlobFormat | None
    # API path of the normalized retained request representation, when a
    # payload blob was stored. Populated by the view, not the summary.
    client_request_url: str | None = None
    # API path of the stored selector output (the policy's thinking trace and
    # action), when its blob was stored. Populated by the view, not the summary.
    selector_output_url: str | None = None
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


class ResolveLinkGrant(BaseModel):
    """A Dari Link grant the routing service already authenticated by its token."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=255)
    # A child token's models, each with its pinned thinking; null for an
    # access token.
    pins: list[LinkPinBody] | None = Field(default=None, max_length=16)
    tags: dict[str, str] | None = Field(default=None, max_length=32)
    # The grant's plans and keys that may serve: the gateway leaves out the
    # ones at their monthly spend limit. Null: all of them.
    credential_ids: list[str] | None = Field(default=None, max_length=50)


class ResolveRouterPayload(BaseModel):
    """Internal request to resolve a router for one routing API key, or for a
    Dari Link grant; exactly one of them."""

    model_config = ConfigDict(extra="forbid")

    api_key: str | None = Field(default=None, min_length=1)
    link_grant: ResolveLinkGrant | None = None
    client_harness: ClientHarness | None = None
    prefix_hashes: list[RoutingPrefixHash] | None = Field(
        default=None,
        max_length=ROUTING_PREFIX_HASHES_MAX_COUNT,
    )
    conversation_id: str | None = Field(default=None, min_length=1, max_length=200)
    include_public_eval_catalog: bool = False

    @model_validator(mode="after")
    def _one_principal(self) -> ResolveRouterPayload:
        if (self.api_key is None) == (self.link_grant is None):
            raise ValueError("Send exactly one of api_key and link_grant.")
        return self


class AutoRouterAuthorizePayload(BaseModel):
    """Internal request to authorize one Auto Router API call."""

    model_config = ConfigDict(extra="forbid")

    api_key: str = Field(min_length=1)


class AutoRouterAuthorizeResponseBody(BaseModel):
    """Who an Auto Router API call bills, and whether it may select."""

    organization_id: str
    autorouting_enabled: bool
    credit_exhausted: bool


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
    cost_per_task_usd: float | None = None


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
    standard_context_limit: int | None = None
    max_output_tokens: int | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )
    supported_thinking_levels: list[ReasoningEffort] | None = None
    default_thinking_level: ReasoningEffort | None = None
    average_output_tokens: dict[ReasoningEffort, int] | None = None
    cost: RouterModelCostResponseBody
    supports_managed_key: bool = True
    fast_mode: bool = False
    fast_mode_cost: RouterModelCostResponseBody | None = None


class ResolveRouterPrefixHitBody(BaseModel):
    """One recent stored conversation-prefix entry matching a resolve lookup.

    Hits can be older than the cache-warmth window: the routing runtime
    downgrades those to conversation-identity-only using updated_at.
    """

    hash: RoutingPrefixHash
    # Client-durable hash tier (no reasoning, item ids, or provider-specific
    # canonicalization); None on entries stored before the loose tier existed.
    loose_hash: RoutingPrefixHash | None = None
    conversation_id: str
    model: str
    provider: str | None = None
    next_model: str | None = None
    next_reasoning_effort: ReasoningEffort | None = None
    message_depth: int
    provider_block_depth: int | None = None
    prompt_anchor_depth: int | None = None
    prompt_tokens: int
    benchmark_replay_depth: int | None = None
    input_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    tool_choice_fp: str
    response_format_fp: str
    # Effective reasoning bucket the entry was written under ("off" groups
    # omitted/off payloads); None on entries stored before buckets existed.
    reasoning_bucket: str | None = None
    # Turns still committed to next_model by a lease-aware policy; None when
    # routing decides per turn.
    lease_turns_remaining: int | None = None
    # Next lease decided ahead of the active one's expiry; adopted by the
    # routing runtime when the countdown runs out.
    pending_lease_model: str | None = None
    pending_lease_reasoning_effort: ReasoningEffort | None = None
    pending_lease_turns: int | None = None
    pending_lease_reason: str | None = None
    pending_lease_output_text: str | None = None
    reason: str | None
    updated_at: datetime


class ResolveRouterModelFallbackBody(BaseModel):
    """A later candidate for a model in a resolved router."""

    config: ResolveRouterModelConfigBody
    subscription: SubscriptionOAuthProvider | None = None


class ResolveRouterResponseBody(BaseModel):
    """Internal response containing router config and decrypted provider keys."""

    router_id: str
    organization_id: str
    api_key_id: str | None
    attributed_user_id: str | None
    enabled_models: list[str]
    provider_keys: ProviderKeys
    provider_auth: dict[str, ResolvedProviderAuthBody] = Field(default_factory=dict)
    provider_key_sources: ResolvedProviderKeySources
    # Model -> the user's plan serving it first (`apiKey`, `subscription`,
    # `credentialId`); provider_keys/provider_auth hold only the router's API
    # credentials.
    provider_credentials: dict[str, dict[str, str]] = Field(default_factory=dict)
    # Model -> what serves it, in order, after model_configs[model] +
    # provider_credentials[model] fail: a plan of `subscription` kind (its
    # token fetched when reached), or, without one, the API credential for
    # `config.provider`. Absent for a model with one candidate.
    model_fallbacks: dict[str, list[ResolveRouterModelFallbackBody]] = Field(
        default_factory=dict
    )
    # Set when a Dari Link token resolved the router: only that grant's
    # subscriptions serve the request.
    link_grant_id: str | None = None
    # Every model the grant can serve this client now; `enabled_models` is
    # what `dari/routing` chooses among.
    link_models: list[str] | None = None
    # Provider or gateway -> the granted API key serving it, whose monthly
    # spend the grant's requests count toward.
    link_key_credential_ids: dict[str, str] | None = None
    # What the gateway words why the grant cannot serve something now from:
    # its granted subscriptions (`kind`, `unavailable_until`), the providers
    # the request wanted that none served, and each model held at its own
    # limit with the plan holding it.
    link_granted: list[dict[str, str | None]] | None = None
    link_unserved: list[str] | None = None
    link_held: dict[str, str] | None = None
    # A child token's models, each with its pinned thinking level.
    link_pins: list[dict[str, str | None]] | None = None
    # Tags a child token carries onto every request it makes.
    link_tags: dict[str, str] | None = None
    zdr: bool = False
    speculative_routing: bool = True
    session_pinning: bool = False
    native_compaction: bool = False
    primary_retries: int = ROUTER_PRIMARY_RETRIES_DEFAULT
    evals: list[ResolveRouterEvalBody]
    eval_score_imputation: bool = True
    image_capability_filtering: bool = True
    allow_long_context: bool = False
    # The routing library treats an ABSENT key as enabled (training-side frozen
    # resolves predate it); managed resolves always send the explicit value.
    lease_context_enabled: bool = True
    # Absent means OFF in the routing library; managed resolves always send it.
    selector_image_input_enabled: bool = True
    public_eval_catalog: list[ResolvePublicEvalCatalogCardBody] | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )
    prefix_hits: list[ResolveRouterPrefixHitBody] = Field(default_factory=list)
    routing_strategy: RoutingStrategy = "dari"
    custom_config: RouterCustomConfigBody | None = None
    role_models: RouterRoleModelsBody = Field(default_factory=RouterRoleModelsBody)
    role_prompts: RouterRolePromptsBody = Field(default_factory=RouterRolePromptsBody)
    model_thinking_levels: dict[str, list[ReasoningEffort]] = Field(
        default_factory=dict
    )
    fast_models: list[str] = Field(default_factory=list)
    model_prices: dict[str, RouterModelCostResponseBody] = Field(default_factory=dict)
    model_configs: dict[str, ResolveRouterModelConfigBody] = Field(default_factory=dict)
    # The request must be refused: the organization's credits are exhausted.
    # Every key source is gated because user-key requests owe the router fee.
    credit_exhausted: bool = False
    # False when the organization is not on the Autorouting plan: the runtime
    # then refuses any request that would need the selector.
    autorouting_enabled: bool = True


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
    # Client-durable hash tier for conversation identity; None from reporters
    # that predate the loose tier.
    loose_prefix_hash: RoutingPrefixHash | None = None
    conversation_id: str
    model: str
    provider: str | None = None
    next_model: str | None = None
    next_reasoning_effort: ReasoningEffort | None = None
    message_depth: int
    lease_depth: int
    provider_block_depth: int | None = None
    prompt_anchor_depth: int | None = None
    input_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    prompt_tokens: int
    benchmark_replay_depth: int | None = None
    tool_choice_fp: str
    response_format_fp: str
    # Effective reasoning bucket the serving request ran with ("off" groups
    # omitted/off payloads). Effort-keyed provider caches partition by this.
    reasoning_bucket: str | None = None
    # Turns still committed to next_model by a lease-aware policy; None when
    # routing decides per turn.
    lease_turns_remaining: int | None = None
    # Next lease decided ahead of the active one's expiry; adopted by the
    # routing runtime when the countdown runs out.
    pending_lease_model: str | None = None
    pending_lease_reasoning_effort: ReasoningEffort | None = None
    pending_lease_turns: int | None = None
    pending_lease_reason: str | None = None
    pending_lease_output_text: str | None = None
    reason: str | None = None


class RoutingToolSkillEventIngest(BaseModel):
    """One content-minimized tool call, skill use, or skill-file read."""

    model_config = ConfigDict(extra="forbid")

    event_type: RoutingToolSkillEventType
    tool_call_id: str | None = Field(default=None, min_length=1, max_length=512)
    exchange_context_hash: RoutingPrefixHash | None = None
    capability_id: str = Field(min_length=1, max_length=512)
    observed_name: str = Field(min_length=1, max_length=512)
    skill_version: str | None = Field(default=None, max_length=256)
    evidence_source: RoutingToolSkillEvidenceSource
    ordinal: int = Field(ge=0)

    @model_validator(mode="after")
    def validate_skill_load_evidence(self) -> RoutingToolSkillEventIngest:
        is_file_read = self.evidence_source == "skill_file_read"
        if (self.event_type == "skill_load") != is_file_read:
            raise ValueError(
                "skill_load events and skill_file_read evidence must be paired."
            )
        return self


class RoutingToolResultObservationIngest(BaseModel):
    """One newly submitted tool result, without its arguments or output."""

    model_config = ConfigDict(extra="forbid")

    tool_call_id: str = Field(min_length=1, max_length=512)
    exchange_context_hash: RoutingPrefixHash | None = None
    ordinal: int = Field(ge=0)


class RoutingGitEventIngest(BaseModel):
    """A GitHub pull request, push, or commit an agent session made."""

    model_config = ConfigDict(extra="forbid")

    # A pull request the agent opened or ran ``gh pr`` on, or a branch it
    # pushed, from a step's tool output; or a commit the Dari CLI's git hook
    # reported, with its branch's open pull request when the hook found one.
    kind: Literal["opened", "referenced", "push", "commit"]
    repository: str = Field(min_length=3, max_length=200)
    number: int | None = Field(default=None, ge=1)
    title: str | None = Field(default=None, max_length=300)
    branch: str | None = Field(default=None, max_length=255)
    commit_sha: str | None = Field(
        default=None, pattern=r"^[0-9a-f]{40}([0-9a-f]{24})?$"
    )
    ordinal: int = Field(ge=0)


class RoutingRequestLinkIngest(BaseModel):
    """A Dari Link request's grant, served thinking, and attribution tags."""

    model_config = ConfigDict(extra="forbid")

    grant_id: str = Field(min_length=1, max_length=200)
    # As X-Dari-Thinking-Level reports it: a level, default, off, or budget:<n>.
    thinking: str | None = Field(default=None, max_length=64)
    tags: dict[str, str] = Field(default_factory=dict, max_length=32)
    # What the request cost in US dollars (a plan's at API prices), and the
    # plan or key that served it, which the grant's monthly limits count.
    cost_usd: Decimal | None = Field(default=None, ge=0)
    credential_id: str | None = Field(default=None, max_length=255)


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
    # The request's billing facts, present as a pair: the router fee is priced
    # from them at ingest and Activity reads them from the request record.
    billing_terminal_outcome: RoutingBillingTerminalOutcome | None = None
    billing_provider_attempts: list[RoutingBillingProviderAttemptPayload] | None = (
        Field(
            default=None,
            max_length=20,
        )
    )
    stream: bool
    zdr: bool
    status: RoutingRequestStatus
    error_code: str | None = None
    error_message: str | None = None
    conversation_id: str | None = None
    agent_session_id: str | None = Field(default=None, max_length=64)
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
    provider_key_source: ResolvedProviderKeySource | None = None
    selector_latency_ms: int | None = None
    provider_latency_ms: int | None = None
    total_latency_ms: int | None = None
    client_request_json: str | None = None
    client_request_format: RoutingRequestBlobFormat | None = None
    client_response_json: str | None = None
    selector: RoutingSelectorIngest | None = None
    decision_details: dict[str, object] | None = None
    provider_call: RoutingProviderCallIngest | None = None
    benchmark_replay_cost_usd: Decimal | None = None
    benchmark_replay_raw_cost_usd: Decimal | None = None
    benchmark_model_id: str | None = Field(default=None, max_length=512)
    benchmark_estimator_version: str | None = Field(default=None, max_length=64)
    benchmark_input_rate_usd_per_mtok: Decimal | None = None
    benchmark_cached_input_rate_usd_per_mtok: Decimal | None = None
    benchmark_cache_write_rate_usd_per_mtok: Decimal | None = None
    benchmark_output_rate_usd_per_mtok: Decimal | None = None
    tool_skill_events: list[RoutingToolSkillEventIngest] = Field(
        default_factory=list,
        max_length=1000,
    )
    tool_result_observations: list[RoutingToolResultObservationIngest] = Field(
        default_factory=list,
        max_length=1000,
    )
    git_events: list[RoutingGitEventIngest] = Field(
        default_factory=list,
        max_length=50,
    )
    prefix_entry: RoutingPrefixEntryIngest | None = None
    touched_prefix_hash: RoutingPrefixHash | None = None
    # Set for a Dari Link token's request, so its app can read the usage back.
    link: RoutingRequestLinkIngest | None = None

    @field_validator("request_metadata", mode="before")
    @classmethod
    def discard_malformed_request_metadata(
        cls,
        value: object,
        info: ValidationInfo,
    ) -> object:
        # Request metadata is optional telemetry. A malformed value must not
        # discard the already-served routing request that carries it.
        return sanitize_routing_request_metadata(
            value,
            message_count=info.data.get("message_count"),
            has_tools=info.data.get("has_tools"),
        )

    @model_validator(mode="after")
    def validate_request_attribution(self) -> RoutingRequestIngestPayload:
        # A Dari Link request is attributed to its grant's user, with no key.
        if (
            self.attributed_user_id is not None
            and self.api_key_id is None
            and self.link is None
        ):
            raise ValueError("api_key_id is required when attributed_user_id is set.")
        if (self.client_request_json is None) != (self.client_request_format is None):
            raise ValueError(
                "client_request_json and client_request_format must be provided together."
            )
        outcome = self.billing_terminal_outcome
        attempts = self.billing_provider_attempts
        if (outcome is None) != (attempts is None):
            raise ValueError(
                "billing_terminal_outcome and billing_provider_attempts must be provided together."
            )
        if outcome is not None and attempts is not None:
            if self.completed_at is None:
                raise ValueError("Billed routing reports require completed_at.")
            validate_routing_billing_provider_attempt_sequence(attempts, outcome)
        ordinals = [event.ordinal for event in self.tool_skill_events]
        if len(ordinals) != len(set(ordinals)):
            raise ValueError("tool_skill_events ordinals must be unique per request.")
        result_ordinals = [
            observation.ordinal for observation in self.tool_result_observations
        ]
        if len(result_ordinals) != len(set(result_ordinals)):
            raise ValueError(
                "tool_result_observations ordinals must be unique per request."
            )
        return self


class RoutingRequestIngestResponseBody(BaseModel):
    """Acknowledgement for one ingested routing request."""

    id: str


class RoutingPrefixStateIngestPayload(BaseModel):
    """Synchronous prefix-state write for one served turn.

    The routing runtime awaits this small write before releasing the
    response's terminal marker, so the immediate next turn can always
    resolve this turn's conversation id and next-model prediction. The full
    request report re-applies the same state idempotently later.
    """

    model_config = ConfigDict(extra="forbid")

    organization_id: str
    router_id: str
    # Stamps prefix-entry freshness exactly like the full report's
    # received_at; require offsets for the same reason.
    received_at: AwareDatetime
    zdr: bool
    prefix_entry: RoutingPrefixEntryIngest | None = None
    touched_prefix_hash: RoutingPrefixHash | None = None

    @model_validator(mode="after")
    def validate_has_state(self) -> RoutingPrefixStateIngestPayload:
        if self.prefix_entry is None and self.touched_prefix_hash is None:
            raise ValueError("prefix_entry or touched_prefix_hash is required.")
        return self


class RoutingPrefixStateIngestResponseBody(BaseModel):
    """Acknowledgement for one applied prefix-state write."""

    applied: bool


ROUTING_SESSION_PIN_KEY_MAX_CHARS = 64
ROUTING_SESSION_PIN_FIELD_MAX_CHARS = 200


class RoutingSessionPinLookupPayload(BaseModel):
    """Internal request for the session pin held under one pin key."""

    model_config = ConfigDict(extra="forbid")

    router_id: str = Field(min_length=1, max_length=255)
    pin_key: str = Field(min_length=1, max_length=ROUTING_SESSION_PIN_KEY_MAX_CHARS)


class RoutingSessionPinBody(BaseModel):
    """One pinned (model, reasoning effort) pair."""

    model: str = Field(min_length=1, max_length=ROUTING_SESSION_PIN_FIELD_MAX_CHARS)
    reasoning_effort: str = Field(
        min_length=1, max_length=ROUTING_SESSION_PIN_FIELD_MAX_CHARS
    )


class RoutingSessionPinLookupResponseBody(BaseModel):
    """The held pin, or null when the pin key has none."""

    pin: RoutingSessionPinBody | None


class RoutingSessionPinUpsertPayload(RoutingSessionPinBody):
    """Set (or overwrite) the pin held under one pin key."""

    model_config = ConfigDict(extra="forbid")

    router_id: str = Field(min_length=1, max_length=255)
    pin_key: str = Field(min_length=1, max_length=ROUTING_SESSION_PIN_KEY_MAX_CHARS)


class RoutingSessionPinUpsertResponseBody(BaseModel):
    """Acknowledgement for one applied session pin write."""

    applied: bool


ROUTING_LEASE_KEY_MAX_CHARS = 512


class RoutingLeaseKeyPayload(BaseModel):
    """Internal request naming one router lease-store key."""

    model_config = ConfigDict(extra="forbid")

    router_id: str = Field(min_length=1, max_length=255)
    lease_key: str = Field(min_length=1, max_length=ROUTING_LEASE_KEY_MAX_CHARS)


class RoutingLeaseBody(BaseModel):
    """One stored router decision: a lease, pin, pending lease, or previous decision."""

    model: str = Field(min_length=1, max_length=ROUTING_SESSION_PIN_FIELD_MAX_CHARS)
    reasoning_effort: ReasoningEffort
    start_turn: int = Field(default=0, ge=0)
    turns_remaining: int = Field(ge=0)
    expires_at: datetime


class RoutingLeaseLookupResponseBody(BaseModel):
    """The unexpired value under one key, or null."""

    lease: RoutingLeaseBody | None


class RoutingLeaseUpsertPayload(RoutingLeaseBody):
    """Set (or overwrite) the value under one key."""

    model_config = ConfigDict(extra="forbid")

    router_id: str = Field(min_length=1, max_length=255)
    lease_key: str = Field(min_length=1, max_length=ROUTING_LEASE_KEY_MAX_CHARS)


class RoutingLeaseAppliedResponseBody(BaseModel):
    """Acknowledgement for one applied lease-store write or delete."""

    applied: bool


class RoutingLeasePrunePayload(BaseModel):
    """Remove one router's expired lease-store values."""

    model_config = ConfigDict(extra="forbid")

    router_id: str = Field(min_length=1, max_length=255)


class RoutingLeasePruneResponseBody(BaseModel):
    """How many expired values were removed."""

    pruned: int


class RoutingPendingLeaseBody(BaseModel):
    """One prefetched lease decision awaiting adoption at expiry."""

    model_config = ConfigDict(extra="forbid")

    model: str
    reasoning_effort: ReasoningEffort
    turns: int = Field(gt=0)
    reason: str | None = None
    output_text: str | None = None


class RoutingPendingLeaseIngestPayload(BaseModel):
    """Stamp (or clear, with null) the conversation's prefetched lease.

    The write targets every recent prefix row of the conversation because the
    prefetch completes asynchronously: rows appended after the policy call
    started must also carry the result for the expiry turn's resolve to see.
    """

    model_config = ConfigDict(extra="forbid")

    router_id: str
    conversation_id: str
    # Conversation block depth when this write was decided (the prefetch's
    # firing turn, or the adoption turn for a clear). Writes decided at a
    # shallower depth than the last applied one are stale and ignored, so a
    # slow prefetch cannot overwrite a newer stamp or a consume-clear.
    decided_at_depth: int = Field(ge=0)
    pending_lease: RoutingPendingLeaseBody | None = None


class RoutingPendingLeaseIngestResponseBody(BaseModel):
    """Acknowledgement with the number of prefix rows updated."""

    updated_rows: int


class RoutingSubscriptionUnavailablePayload(BaseModel):
    """A user's personal subscription refused a request for lack of quota."""

    model_config = ConfigDict(extra="forbid")

    user_id: str
    oauth_provider: SubscriptionOAuthProvider
    # The exhausted subscription; omitted holds the one routing uses now.
    credential_id: str | None = None
    unavailable_until: datetime
    reason: str = Field(min_length=1, max_length=500)
    # The one model the subscription refused at its own usage limit; omitted
    # holds the whole subscription.
    model: str | None = Field(default=None, min_length=1, max_length=200)
    # A Dari Link grant served the request: whether another plan is available
    # is judged among the grant's subscriptions only.
    link_grant_id: str | None = None


class RoutingSubscriptionUnavailableResponseBody(BaseModel):
    """Whether a hold landed, and whether another subscription now serves.

    For a model hold, `next_available` means the router's other models serve
    a retry.
    """

    updated: bool
    next_available: bool = False


class RoutingNextSubscriptionPayload(BaseModel):
    """A retry must use a plan with quota for the same model."""

    model_config = ConfigDict(extra="forbid")

    user_id: str
    oauth_provider: SubscriptionOAuthProvider
    model: str = Field(min_length=1, max_length=200)
    link_grant_id: str | None = None


class RoutingNextSubscriptionResponseBody(BaseModel):
    credential_id: str | None = None
    api_key: str | None = None


class RoutingSubscriptionUsageWindowPayload(BaseModel):
    """One quota window a personal subscription's response reported."""

    model_config = ConfigDict(extra="forbid")

    minutes: int = Field(gt=0)
    utilization: float = Field(ge=0, le=1)
    resets_at: datetime
    model_family: Literal["fable"] | None = None


class RoutingSubscriptionUsagePayload(BaseModel):
    """How much of its quota a personal subscription's response reported used."""

    model_config = ConfigDict(extra="forbid")

    user_id: str
    credential_id: str
    utilization: float = Field(ge=0, le=1)
    resets_at: datetime
    # Empty from routing revisions that predate per-window reports.
    windows: list[RoutingSubscriptionUsageWindowPayload] = Field(default_factory=list)


class RecordRoutingUsagePayload(BaseModel):
    """Internal request to bill one managed-key routed LLM call to an org."""

    model_config = ConfigDict(extra="forbid")

    organization_id: str = Field(min_length=1)
    router_id: str = Field(min_length=1)
    # Every built-in execution provider is accepted so a provider gaining
    # managed-key support cannot silently drop spend records; gateways and
    # amazon-bedrock are BYOK-only today.
    provider: Literal[
        "fireworks",
        "openai",
        "anthropic",
        "meta",
        "openrouter",
        "vercel-ai-gateway",
        "xai",
        "google",
        "opencode-go",
        "github-copilot",
        "vercel-token-pass",
        "dari",
        "amazon-bedrock",
    ]
    model: str = Field(min_length=1)
    provider_request_id: str = Field(min_length=1)
    input_tokens: int = Field(ge=0)
    cached_input_tokens: int = Field(ge=0, default=0)
    output_tokens: int = Field(ge=0)
    usage_estimated: bool = False
    input_cost_usd: Decimal | None = None
    cached_input_cost_usd: Decimal | None = None
    output_cost_usd: Decimal | None = None
    total_cost_usd: Decimal = Field(ge=0)
    started_at: AwareDatetime
    ended_at: AwareDatetime

    @model_validator(mode="after")
    def validate_timing(self) -> RecordRoutingUsagePayload:
        if self.ended_at < self.started_at:
            raise ValueError("ended_at cannot precede started_at.")
        return self


class RecordRoutingUsageResponseBody(BaseModel):
    """Internal response after recording one routed LLM call."""

    event_id: str
