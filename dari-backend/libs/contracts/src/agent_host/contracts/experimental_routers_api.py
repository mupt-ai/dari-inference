"""HTTP transport schemas for experimental routers."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ExperimentalRouterResponseBody(BaseModel):
    """A router an organization published for `dari <any agent> --template <name>`."""

    flag: str
    name: str
    description: str | None = None
    allow_byok: bool
    allow_managed: bool
    source_router_id: str
    # Whether the caller's organization published it, and so may change it.
    yours: bool
    updated_at: datetime


class ExperimentalRoutersResponseBody(BaseModel):
    experimental_routers: list[ExperimentalRouterResponseBody]


class PublishExperimentalRouterPayload(BaseModel):
    """Publish one of the organization's routers. Everything but the router defaults to the router's own: its name, and a template name made from it."""

    model_config = ConfigDict(extra="forbid")

    source_router_id: str = Field(min_length=1)
    flag: str | None = Field(default=None, max_length=64)
    name: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    # After the caller's subscriptions: their own key, then Dari credits.
    allow_byok: bool = True
    allow_managed: bool = True
