"""Internal contracts for routed conversation title generation."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ConversationTitleGeneration = Literal["initial", "refresh"]
ConversationTitleTrigger = Literal["initial_candidate", "user_turn"]


class RoutingConversationTitleEligibilityPayload(BaseModel):
    """Describe why the runtime has useful title context for this request."""

    model_config = ConfigDict(extra="forbid")

    trigger: ConversationTitleTrigger


class RoutingConversationTitleEligibilityResponseBody(BaseModel):
    """The generation slot currently available for this conversation."""

    generation: ConversationTitleGeneration | None = None


class RoutingConversationTitleIngestPayload(BaseModel):
    """Store a generated title for an ingested routing request."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=16_384)


class RoutingConversationTitleIngestResponseBody(BaseModel):
    """Whether the title was still eligible and stored."""

    updated: bool
