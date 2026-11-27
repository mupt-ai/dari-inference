"""Content-free observability metadata accepted from the routing runtime."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from .reasoning_api import ReasoningEffort


class _RoutingObservabilityModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


_MAX_OBSERVABILITY_COUNT = 2_147_483_647
_BoundedCount = Annotated[
    int,
    Field(ge=0, le=_MAX_OBSERVABILITY_COUNT),
]


class _RoutingItemCounts(_RoutingObservabilityModel):
    total: _BoundedCount
    message: _BoundedCount
    reasoning: _BoundedCount
    tool_call: _BoundedCount
    tool_result: _BoundedCount
    hosted_tool_call: _BoundedCount
    hosted_tool_result: _BoundedCount

    @model_validator(mode="after")
    def validate_total(self) -> _RoutingItemCounts:
        if self.total != (
            self.message
            + self.reasoning
            + self.tool_call
            + self.tool_result
            + self.hosted_tool_call
            + self.hosted_tool_result
        ):
            raise ValueError("item count total does not match item-kind counts")
        return self


class _RoutingMessageRoleCounts(_RoutingObservabilityModel):
    system: _BoundedCount
    developer: _BoundedCount
    user: _BoundedCount
    assistant: _BoundedCount


class _RoutingToolKindCounts(_RoutingObservabilityModel):
    function: _BoundedCount
    custom: _BoundedCount
    hosted: _BoundedCount


class _RoutingDeclaredToolCounts(_RoutingToolKindCounts):
    total: _BoundedCount

    @model_validator(mode="after")
    def validate_total(self) -> _RoutingDeclaredToolCounts:
        if self.total != self.function + self.custom + self.hosted:
            raise ValueError("declared tool total does not match tool-kind counts")
        return self


class _RoutingItemContentModalityCounts(_RoutingObservabilityModel):
    text: _BoundedCount
    image: _BoundedCount


class _RoutingContinuationStateCounts(_RoutingObservabilityModel):
    total: _BoundedCount
    openai_reasoning: _BoundedCount
    anthropic_thinking: _BoundedCount
    anthropic_redacted_thinking: _BoundedCount
    # Defaulted while routing revisions that predate it still report.
    google_thought_signatures: _BoundedCount = 0

    @model_validator(mode="after")
    def validate_total(self) -> _RoutingContinuationStateCounts:
        if self.total != (
            self.openai_reasoning
            + self.anthropic_thinking
            + self.anthropic_redacted_thinking
            + self.google_thought_signatures
        ):
            raise ValueError(
                "continuation-state total does not match state-kind counts"
            )
        return self


class _RoutingRequestControls(_RoutingObservabilityModel):
    reasoning_effort: ReasoningEffort | None = None
    reasoning_enabled: bool | None = None
    response_format: Literal["text", "json_object", "json_schema"] | None = None
    tool_choice: (
        Literal[
            "any",
            "auto",
            "custom",
            "function",
            "hosted",
            "none",
            "required",
        ]
        | None
    ) = None
    parallel_tool_calls: bool | None = None


AgentRequestClass = Literal[
    "main", "subagent", "workflow", "auxiliary", "compaction", "side_reply", "unknown"
]


class RoutingAgentContext(_RoutingObservabilityModel):
    requestClass: AgentRequestClass
    agentId: str | None = Field(default=None, max_length=200)
    parentAgentId: str | None = Field(default=None, max_length=200)
    agentType: str | None = Field(default=None, max_length=200)


class _RoutingRequestObservabilityMetadata(_RoutingObservabilityModel):
    schema_version: Literal[1]
    agent_context: RoutingAgentContext | None = None
    item_counts: _RoutingItemCounts
    message_role_counts: _RoutingMessageRoleCounts
    tool_call_counts: _RoutingToolKindCounts
    declared_tool_counts: _RoutingDeclaredToolCounts
    item_content_modality_counts: _RoutingItemContentModalityCounts
    continuation_state_counts: _RoutingContinuationStateCounts
    instructions_present: bool
    reasoning_history_present: bool
    prompt_cache_key_present: bool
    user_present: bool
    controls: _RoutingRequestControls
    # The name of the user's plan that served the request: its label, else its
    # account's email.
    subscription_account: str | None = Field(default=None, max_length=320)

    @model_validator(mode="after")
    def validate_derived_values(self) -> _RoutingRequestObservabilityMetadata:
        role_total = (
            self.message_role_counts.system
            + self.message_role_counts.developer
            + self.message_role_counts.user
            + self.message_role_counts.assistant
        )
        if role_total != self.item_counts.message:
            raise ValueError("message role counts do not match message item count")
        if (
            self.message_role_counts.system > 0
            or self.message_role_counts.developer > 0
        ) and not self.instructions_present:
            raise ValueError(
                "system or developer messages require instructions presence"
            )
        tool_call_total = self.item_counts.tool_call + self.item_counts.hosted_tool_call
        if (
            self.tool_call_counts.function
            + self.tool_call_counts.custom
            + self.tool_call_counts.hosted
            != tool_call_total
        ):
            raise ValueError("tool-call kind counts do not match tool-call items")
        if self.reasoning_history_present != (self.item_counts.reasoning > 0):
            raise ValueError(
                "reasoning-history presence does not match reasoning item count"
            )
        return self


def sanitize_routing_request_metadata(
    value: object,
    *,
    message_count: int | None = None,
    has_tools: bool | None = None,
) -> dict[str, object] | None:
    """Return only the fixed ZDR-safe schema; discard malformed metadata."""
    if value is None:
        return None
    try:
        metadata = _RoutingRequestObservabilityMetadata.model_validate(value)
    except ValidationError:
        return None
    if message_count is not None and metadata.item_counts.message != message_count:
        return None
    if has_tools is not None and (metadata.declared_tool_counts.total > 0) != has_tools:
        return None
    return metadata.model_dump(exclude_none=True)
