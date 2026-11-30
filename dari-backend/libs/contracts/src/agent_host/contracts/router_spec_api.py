"""A router spec: everything a router is, as one shareable document.

The same spec runs on hosted Dari and on a self-hosted gateway. It names no
credentials: how each model is paid for is chosen by whoever sets the router
up, within what `payment.allow` permits. Settings under `hosted` apply only on
hosted Dari.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .reasoning_api import ReasoningEffort
from .routing_api import (
    ROUTER_CUSTOM_RULES_MAX_COUNT,
    ROUTER_PRIMARY_RETRIES_DEFAULT,
    ROUTER_PRIMARY_RETRIES_MAX,
    RouterCustomRuleBody,
)

PaymentKind = Literal["subscription", "key", "credits"]
PAYMENT_KINDS: tuple[PaymentKind, ...] = ("subscription", "key", "credits")


class RouterSpecModelBody(BaseModel):
    """One model the router may serve. A bare string is its id."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    # Thinking levels offered; omitted offers every level the model supports.
    thinking: list[ReasoningEffort] | None = None
    # Who serves the model, when not the catalog's default provider.
    provider: str | None = None
    # Prefer this model when a request asks for speed.
    fast: bool = False
    # Where the model is served from, in order: "plan", "reset", "key", "managed".
    # Omitted: ["plan"] when a plan serves the model, else ["key"].
    sources: list[str] | None = None


class RouterSpecRoleBody(BaseModel):
    """A fixed model for an agent role, and text added to its system prompt."""

    model_config = ConfigDict(extra="forbid")

    model: str | None = None
    prompt: str | None = Field(default=None, max_length=4000)


class RouterSpecRolesBody(BaseModel):
    """Subagents include workflow agents; background requests use neither."""

    model_config = ConfigDict(extra="forbid")

    main: RouterSpecRoleBody = Field(default_factory=RouterSpecRoleBody)
    subagent: RouterSpecRoleBody = Field(default_factory=RouterSpecRoleBody)


class RouterSpecRoutingBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Pick once when a session starts, then keep that model.
    session_pinning: bool = False
    # Retries on the picked model before the request fails.
    retries: int = Field(
        default=ROUTER_PRIMARY_RETRIES_DEFAULT, ge=0, le=ROUTER_PRIMARY_RETRIES_MAX
    )
    # Your own rules, tried in order; without them Dari Routing picks.
    rules: list[RouterCustomRuleBody] = Field(
        default_factory=list, max_length=ROUTER_CUSTOM_RULES_MAX_COUNT
    )


class RouterSpecPaymentBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The ways the router may be paid for, tried in this order for each model:
    # the user's subscription, their own API key, then Dari credits.
    allow: list[PaymentKind] = Field(default_factory=lambda: list(PAYMENT_KINDS))

    @field_validator("allow")
    @classmethod
    def _ordered(cls, value: list[PaymentKind]) -> list[PaymentKind]:
        return [kind for kind in PAYMENT_KINDS if kind in value]


class RouterSpecHostedBody(BaseModel):
    """Settings only hosted Dari has."""

    model_config = ConfigDict(extra="forbid")

    speculative_routing: bool = True
    eval_score_imputation: bool = True
    allow_long_context: bool = False
    image_capability_filtering: bool = True
    lease_context: bool = True
    selector_image_input: bool = True
    # Output token budget per model and thinking level.
    output_token_overrides: dict[str, dict[ReasoningEffort, int]] = Field(
        default_factory=dict
    )


class RouterSpecBody(BaseModel):
    """Everything a router is. Omitted settings take their defaults."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    models: list[RouterSpecModelBody] = Field(min_length=1)
    # Spend a banked reset only when a plan would stay out this long.
    # Omitted: 24.
    reset_min_hours: int | None = Field(default=None, ge=0)
    roles: RouterSpecRolesBody = Field(default_factory=RouterSpecRolesBody)
    routing: RouterSpecRoutingBody = Field(default_factory=RouterSpecRoutingBody)
    payment: RouterSpecPaymentBody = Field(default_factory=RouterSpecPaymentBody)
    # Let Codex compact context server-side with the provider's compaction.
    native_compaction: bool = False
    # A coding agent's own models, served to it in place of `models`. Only a
    # self-hosted gateway runs these for now.
    agents: dict[str, list[str]] = Field(default_factory=dict)
    hosted: RouterSpecHostedBody = Field(default_factory=RouterSpecHostedBody)

    @field_validator("models", mode="before")
    @classmethod
    def _bare_ids(cls, value: object) -> object:
        if isinstance(value, list):
            return [{"id": item} if isinstance(item, str) else item for item in value]
        return value

    @model_validator(mode="after")
    def _consistent(self) -> RouterSpecBody:
        ids = [model.id for model in self.models]
        duplicates = sorted({model for model in ids if ids.count(model) > 1})
        if duplicates:
            raise ValueError(f"models lists {', '.join(duplicates)} more than once.")
        for role in ("main", "subagent"):
            model = getattr(self.roles, role).model
            if model is not None and model not in ids:
                raise ValueError(
                    f"roles.{role}.model must be one of the router's models."
                )
        if not self.payment.allow:
            raise ValueError("payment.allow needs at least one way to pay.")
        return self


class ApplyRouterSpecPayload(BaseModel):
    """Create a router from a spec, or update one to match it. The spec comes
    as JSON, or as the YAML file's text."""

    model_config = ConfigDict(extra="forbid")

    spec: RouterSpecBody | None = None
    spec_yaml: str | None = Field(default=None, max_length=200_000)
    # The router to update; omitted, the router named like the spec, or a new
    # one when there is none.
    router_id: str | None = None

    @model_validator(mode="after")
    def _one_spec(self) -> ApplyRouterSpecPayload:
        if (self.spec is None) == (self.spec_yaml is None):
            raise ValueError("Send spec or spec_yaml.")
        return self
