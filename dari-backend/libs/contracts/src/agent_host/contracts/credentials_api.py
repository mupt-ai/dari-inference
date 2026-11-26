"""HTTP transport schemas for organization credential routes."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .credentials import (
    CredentialAuthScheme,
    CredentialKind,
    CredentialScope,
    SubscriptionOAuthProvider,
)


AWS_REGION_PATTERN = r"^[a-z0-9]+(?:-[a-z0-9]+)+-[0-9]+$"
AWS_ROLE_ARN_PATTERN = r"^arn:aws(?:-[a-z]+)?:iam::[0-9]{12}:role/[\w+=,.@/-]+$"
# The resource origin only (https://<resource>.services.ai.azure.com); Dari
# appends the OpenAI or Anthropic path per model.
AZURE_ENDPOINT_PATTERN = (
    r"^https://[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?(?::[0-9]{1,5})?$"
)


def normalize_azure_endpoint(value: object) -> object:
    return value.strip().rstrip("/") if isinstance(value, str) else value


class ApiKeyProviderCredentialBody(BaseModel):
    """Plaintext API key accepted only on typed credential writes."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["api_key"]
    api_key: str = Field(min_length=1)


class AwsSigV4ProviderCredentialBody(BaseModel):
    """Plaintext AWS IAM material accepted only on typed credential writes."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["aws_sigv4"]
    access_key_id: str = Field(min_length=1)
    secret_access_key: str = Field(min_length=1)
    session_token: str | None = None
    region: str = Field(pattern=AWS_REGION_PATTERN)


class AwsAssumeRoleProviderCredentialBody(BaseModel):
    """IAM role in the customer's account that Dari assumes to sign Bedrock requests."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["aws_assume_role"]
    role_arn: str = Field(max_length=2048, pattern=AWS_ROLE_ARN_PATTERN)
    region: str = Field(pattern=AWS_REGION_PATTERN)


class AzureApiKeyProviderCredentialBody(BaseModel):
    """Microsoft Azure resource key and endpoint accepted only on typed credential writes."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["azure_api_key"]
    api_key: str = Field(min_length=1)
    endpoint: str = Field(max_length=1000, pattern=AZURE_ENDPOINT_PATTERN)

    @field_validator("endpoint", mode="before")
    @classmethod
    def strip_endpoint(cls, value: object) -> object:
        return normalize_azure_endpoint(value)


ProviderCredentialBody = Annotated[
    ApiKeyProviderCredentialBody
    | AwsSigV4ProviderCredentialBody
    | AwsAssumeRoleProviderCredentialBody
    | AzureApiKeyProviderCredentialBody,
    Field(discriminator="type"),
]


class CreateProviderCredentialPayload(BaseModel):
    """Create one typed provider credential."""

    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=120)
    provider: str = Field(min_length=1, max_length=120)
    auth: ProviderCredentialBody


class UpdateProviderCredentialPayload(BaseModel):
    """Update metadata or replace the secret for one provider credential."""

    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=120)
    auth: ProviderCredentialBody | None = None
    region: str | None = Field(default=None, pattern=AWS_REGION_PATTERN)
    endpoint: str | None = Field(
        default=None, max_length=1000, pattern=AZURE_ENDPOINT_PATTERN
    )

    @field_validator("endpoint", mode="before")
    @classmethod
    def strip_endpoint(cls, value: object) -> object:
        return normalize_azure_endpoint(value)

    @model_validator(mode="after")
    def reject_ambiguous_metadata_updates(self) -> UpdateProviderCredentialPayload:
        if self.auth is not None and (
            self.region is not None or self.endpoint is not None
        ):
            raise ValueError("region and endpoint cannot be combined with auth")
        if self.region is not None and self.endpoint is not None:
            raise ValueError("region cannot be combined with endpoint")
        return self


class SubscriptionUsageWindowBody(BaseModel):
    """One quota window of a subscription: its name, length, share used, and reset."""

    model_config = ConfigDict(from_attributes=True)

    # What to call it on screen: "5 Hour", "Weekly", "Claude Fable Weekly".
    label: str
    minutes: int
    utilization: float
    resets_at: datetime
    model_family: Literal["fable"] | None = None


class SubscriptionUsageBody(BaseModel):
    """How much of its quota a subscription last reported used.

    ``utilization`` and ``resets_at`` are the tightest window's; ``windows``
    lists every window that has not reset, shortest first, as shown: a held
    plan's window is full.
    """

    model_config = ConfigDict(from_attributes=True)

    utilization: float
    resets_at: datetime
    windows: list[SubscriptionUsageWindowBody]


class SubscriptionModelHoldBody(BaseModel):
    """One model a subscription refused at its usage limit, until it resets."""

    model_config = ConfigDict(from_attributes=True)

    model: str
    display_name: str
    unavailable_until: datetime
    reason: str


class OrganizationCredentialResponseBody(BaseModel):
    """Non-secret organization credential metadata."""

    id: str
    name: str
    label: str | None
    provider: str | None
    auth_scheme: CredentialAuthScheme | None
    safe_metadata: dict[str, str]
    payload_version: int
    credential_kind: CredentialKind
    credential_scope: CredentialScope
    owner_user_id: str | None
    oauth_provider: SubscriptionOAuthProvider | None
    created_by_user_id: str
    updated_by_user_id: str
    created_at: datetime
    updated_at: datetime
    last_used_at: datetime | None = None
    unavailable_until: datetime | None = None
    unavailable_reason: str | None = None
    model_holds: list[SubscriptionModelHoldBody] = Field(default_factory=list)
    subscription_active: bool = False
    auto_redeem_resets: bool = False
    deleted_at: datetime | None = None
    usage: SubscriptionUsageBody | None = None


class LocalSubscriptionResponseBody(BaseModel):
    """A plan connected on the user's own gateway; read-only here, managed with the CLI."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    gateway_id: str
    gateway_name: str
    local_id: str
    provider: SubscriptionOAuthProvider
    label: str | None
    account_email: str | None
    plan: str | None
    connected_at: datetime
    updated_at: datetime
    last_used_at: datetime | None = None
    unavailable_until: datetime | None = None
    unavailable_reason: str | None = None
    model_holds: list[SubscriptionModelHoldBody] = Field(default_factory=list)
    usage: SubscriptionUsageBody | None = None


class SubscriptionResetBody(BaseModel):
    """A banked limit reset of a ChatGPT or Claude Code subscription."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    label: str
    expires_at: datetime | None
    # Whether the provider would honor it now.
    usable: bool


class SubscriptionResetsResponseBody(BaseModel):
    """The resets a subscription has left, the soonest to expire first."""

    resets: list[SubscriptionResetBody]
    # Set when the provider refused to list them now: when this last list was
    # read. Spending one still checks a fresh list.
    read_at: datetime | None = None


class UseSubscriptionResetResponseBody(BaseModel):
    """The provider's answer to spending a reset."""

    # "reset" when the provider restored the plan; "unavailable" when the
    # reset is already spent or gone and "not_usable" when it can't be used
    # yet, both checked before asking; otherwise the provider's own reason,
    # such as "nothing_to_reset" (ChatGPT) or "cooldown" (Claude).
    result: str


class AwsAssumeRoleTrustBody(BaseModel):
    """Principal and External ID a customer role must trust for Dari to assume it."""

    principal_arn: str
    external_id: str


class OrganizationCredentialsResponseBody(BaseModel):
    """Organization credential list response."""

    credentials: list[OrganizationCredentialResponseBody]
    # The caller's plans on their own gateways; never in `credentials`.
    local_subscriptions: list[LocalSubscriptionResponseBody] = Field(
        default_factory=list
    )
    # False until the organization is on the Autorouting plan; without it only
    # routers with a single model and thinking level serve requests.
    autorouting_allowed: bool
    # None when this deployment has no AWS identity for AssumeRole credentials.
    aws_assume_role: AwsAssumeRoleTrustBody | None = None


class StartSubscriptionOAuthPayload(BaseModel):
    """Start a provider subscription authorization flow."""

    model_config = ConfigDict(extra="forbid")

    provider: SubscriptionOAuthProvider
    # Reconnect this existing subscription; omitted connects another one.
    credential_name: str | None = Field(default=None, min_length=1)
    # `dari accounts subscription move` names the plan on this computer it
    # moves here (its gateway's id for it), which holds the same account.
    moving_from: str | None = Field(default=None, min_length=1)


class StartSubscriptionOAuthResponseBody(BaseModel):
    """Browser instructions for a subscription authorization flow."""

    provider: SubscriptionOAuthProvider
    session_token: str
    authorization_url: str
    expires_at: datetime
    user_code: str | None = None


class SetSubscriptionAutoResetPayload(BaseModel):
    """Let Dari spend a ChatGPT or Claude Code subscription's banked resets, or stop."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool


class RenameSubscriptionPayload(BaseModel):
    """Name one of the caller's subscriptions; empty or null clears the name."""

    model_config = ConfigDict(extra="forbid")

    label: str | None = Field(default=None, max_length=120)


class CompleteSubscriptionOAuthPayload(BaseModel):
    """Finish a provider subscription authorization flow."""

    model_config = ConfigDict(extra="forbid")

    session_token: str = Field(min_length=1)
    authorization_response: str = ""
