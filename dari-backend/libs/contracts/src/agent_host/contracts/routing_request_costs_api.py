"""Content-free, routing-key-scoped pricing lookup contracts."""

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class RoutingRequestCostsPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    api_key: str = Field(min_length=1, max_length=4096)
    request_ids: list[UUID] = Field(min_length=1, max_length=1000)

    @field_validator("request_ids")
    @classmethod
    def unique_request_ids(cls, ids: list[UUID]) -> list[UUID]:
        if len(set(ids)) != len(ids):
            raise ValueError("Request IDs must be unique.")
        return ids


class RoutingRequestCost(BaseModel):
    request_id: str
    model_cost_usd: str | None
    selected_model: str | None
    provider_key_source: str | None


class RoutingRequestCostsResponse(BaseModel):
    data: list[RoutingRequestCost]
    complete: bool
