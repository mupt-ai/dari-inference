"""Internal contracts for routed conversation title generation."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .routing_api import RoutingSourceProtocol


class RoutingConversationTitleIngestPayload(BaseModel):
    """Complete a title-generation claim for an ingested routing request."""

    model_config = ConfigDict(extra="forbid")

    # Optional only while routing instances using the pre-claim title contract
    # may coexist with the updated API during a rolling deployment.
    claim_token: str | None = Field(default=None, min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=16_384)


class RoutingConversationTitleIngestResponseBody(BaseModel):
    """Whether a title was stored on the routing request."""

    updated: bool


class RoutingConversationTitleClaimPayload(BaseModel):
    """Request an exclusive generation lease for one conversation."""

    model_config = ConfigDict(extra="forbid")

    organization_id: str = Field(min_length=1)
    router_id: str = Field(min_length=1)
    api_key_id: str | None = None
    attributed_user_id: str | None = None
    source_protocol: RoutingSourceProtocol
    conversation_id: str = Field(min_length=1, max_length=200)
    request_id: str = Field(min_length=1, max_length=200)
    zdr: bool
    trigger: Literal["initial_candidate", "user_turn"]
    observed_user_turn_count: int = Field(ge=0, le=1_000_000)
    user_turn_key: str | None = Field(
        default=None,
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-f]{64}$",
    )

    @model_validator(mode="after")
    def validate_user_turn_key(self) -> RoutingConversationTitleClaimPayload:
        has_turn_key = self.user_turn_key is not None
        if has_turn_key != (self.trigger == "user_turn"):
            raise ValueError("user_turn_key is required exactly for user_turn claims")
        return self


class RoutingConversationTitleClaimResponseBody(BaseModel):
    """The opaque completion token when this request owns generation."""

    claim_token: str | None = None


class RoutingConversationTitleClaimReleasePayload(BaseModel):
    """Release a failed generation lease without storing a title."""

    model_config = ConfigDict(extra="forbid")

    claim_token: str = Field(min_length=1, max_length=128)


class RoutingConversationTitleClaimReleaseResponseBody(BaseModel):
    """Whether the active claim was released."""

    released: bool
