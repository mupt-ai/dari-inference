"""Contracts for routing billing admission and finalization."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictStr,
    model_validator,
)

from agent_host.domain import (
    BillingPolicyVersion,
    ROUTING_BILLING_ADMISSION_ACTION_BY_CODE,
    RoutingBillingAdmissionAction,
    RoutingBillingAdmissionDenialCode,
    RoutingBillingTerminalOutcome,
)


# What actually served a request. Routers are configured with a user or managed
# key, but a personal subscription (Codex, Claude Code) can take over at request
# time, and that traffic is not billed per token — so it is reported separately
# from the key the router was configured with.
ResolvedProviderKeySource = Literal["user", "managed", "subscription"]
ResolvedProviderKeySources = dict[str, ResolvedProviderKeySource]
RoutingBillingProviderAttemptOutcome = Literal[
    "completed",
    "provider_failed",
    "customer_canceled",
]
NonNegativeStrictInt = Annotated[int, Field(strict=True, ge=0)]


def _validate_non_negative_decimal_string(value: str) -> str:
    if not value or value != value.strip():
        raise ValueError("Money values must be non-empty decimal strings.")
    try:
        amount = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError("Money values must be decimal strings.") from exc
    if not amount.is_finite() or amount < 0:
        raise ValueError("Money values must be finite and non-negative.")
    return value


NonNegativeDecimalString = Annotated[
    StrictStr,
    AfterValidator(_validate_non_negative_decimal_string),
]


class RoutingBillingAdmissionDeniedBody(BaseModel):
    """Stable public reason and recovery action for one HTTP 402 denial."""

    model_config = ConfigDict(extra="forbid")

    code: RoutingBillingAdmissionDenialCode
    message: str = Field(min_length=1, max_length=500)
    action: RoutingBillingAdmissionAction

    @model_validator(mode="after")
    def validate_recovery_action(self) -> RoutingBillingAdmissionDeniedBody:
        if self.action != ROUTING_BILLING_ADMISSION_ACTION_BY_CODE[self.code]:
            raise ValueError("Billing admission code and recovery action do not match.")
        return self


class RoutingBillingProviderAttemptPayload(BaseModel):
    """Authoritative facts for one provider attempt, without financial policy."""

    model_config = ConfigDict(extra="forbid")

    provider: str = Field(min_length=1, max_length=240)
    model: str = Field(min_length=1, max_length=240)
    provider_key_source: ResolvedProviderKeySource
    role: Literal["primary", "fallback"]
    attempt: Annotated[int, Field(strict=True, ge=1, le=20)]
    outcome: RoutingBillingProviderAttemptOutcome
    provider_request_id: str | None = Field(default=None, min_length=1, max_length=512)
    provider_input_tokens: NonNegativeStrictInt | None = None
    provider_cache_read_tokens: NonNegativeStrictInt | None = None
    provider_cache_write_tokens: NonNegativeStrictInt | None = None
    provider_output_tokens: NonNegativeStrictInt | None = None
    provider_input_cost_usd: NonNegativeDecimalString | None = None
    provider_cache_read_cost_usd: NonNegativeDecimalString | None = None
    provider_cache_write_cost_usd: NonNegativeDecimalString | None = None
    provider_output_cost_usd: NonNegativeDecimalString | None = None
    provider_cost_usd: NonNegativeDecimalString | None = None
    provider_pricing_known: StrictBool
    usage_estimated: StrictBool = False

    @model_validator(mode="after")
    def validate_cost_facts(self) -> RoutingBillingProviderAttemptPayload:
        provider_costs = (
            self.provider_input_cost_usd,
            self.provider_cache_read_cost_usd,
            self.provider_cache_write_cost_usd,
            self.provider_output_cost_usd,
            self.provider_cost_usd,
        )
        if (
            self.provider_pricing_known
            and not all(value is not None for value in provider_costs)
        ) or (
            not self.provider_pricing_known
            and any(value is not None for value in provider_costs)
        ):
            raise ValueError(
                "Known provider pricing requires all five costs; unknown pricing requires null costs."
            )
        return self


def validate_routing_billing_provider_attempt_sequence(
    provider_attempts: list[RoutingBillingProviderAttemptPayload],
    terminal_outcome: RoutingBillingTerminalOutcome,
) -> None:
    """Validate one immutable retry/fallback sequence shared by both wire records."""
    if terminal_outcome == "selection":
        if provider_attempts:
            raise ValueError("Auto Router selections carry no provider attempts.")
        return
    attempt_keys = [(attempt.role, attempt.attempt) for attempt in provider_attempts]
    if len(attempt_keys) != len(set(attempt_keys)):
        raise ValueError("Provider attempt role/number pairs must be unique.")
    if terminal_outcome == "completed" and not provider_attempts:
        raise ValueError("Completed execution events require a provider attempt.")
    if not provider_attempts:
        return
    final_attempt_outcome = provider_attempts[-1].outcome
    canceled_between_attempts = (
        terminal_outcome == "customer_canceled"
        and final_attempt_outcome == "provider_failed"
    )
    if final_attempt_outcome != terminal_outcome and not canceled_between_attempts:
        raise ValueError("The final provider attempt must match the terminal outcome.")
    if any(attempt.outcome != "provider_failed" for attempt in provider_attempts[:-1]):
        raise ValueError("Only the final provider attempt may complete or be canceled.")
    fallback_started = False
    role_identities: dict[str, tuple[str, str, str]] = {}
    role_counts: dict[str, int] = {"primary": 0, "fallback": 0}
    for attempt in provider_attempts:
        if attempt.role == "fallback":
            fallback_started = True
        elif fallback_started:
            raise ValueError("Primary attempts cannot follow fallback attempts.")
        role_counts[attempt.role] += 1
        if attempt.attempt != role_counts[attempt.role]:
            raise ValueError(
                "Provider attempt numbers must be contiguous within each role."
            )
        identity = (attempt.provider, attempt.model, attempt.provider_key_source)
        previous_identity = role_identities.setdefault(attempt.role, identity)
        if previous_identity != identity:
            raise ValueError(
                "Provider identity and key source must be stable within a role."
            )


class RoutingBillingFinalizationPayload(BaseModel):
    """Immutable terminal facts used by the canonical Python calculator."""

    model_config = ConfigDict(extra="forbid")

    request_id: str = Field(min_length=1, max_length=200)
    organization_id: str = Field(min_length=1)
    billing_policy_version: BillingPolicyVersion
    event_schema_version: Literal[1]
    provider_attempts: list[RoutingBillingProviderAttemptPayload] = Field(
        default_factory=list,
        max_length=20,
    )
    benchmark_replay_cost_usd: NonNegativeDecimalString | None = None
    benchmark_pricing_known: StrictBool
    terminal_outcome: RoutingBillingTerminalOutcome
    admitted_at: AwareDatetime
    finalized_at: AwareDatetime

    @model_validator(mode="after")
    def validate_terminal_facts(self) -> RoutingBillingFinalizationPayload:
        if self.benchmark_pricing_known != (self.benchmark_replay_cost_usd is not None):
            raise ValueError(
                "Known benchmark pricing requires a cost; unknown pricing requires null."
            )
        if self.finalized_at < self.admitted_at:
            raise ValueError("finalized_at cannot precede admitted_at.")
        if self.terminal_outcome == "selection" and self.benchmark_pricing_known:
            raise ValueError("Auto Router selections carry no benchmark replay.")
        validate_routing_billing_provider_attempt_sequence(
            self.provider_attempts, self.terminal_outcome
        )
        return self
