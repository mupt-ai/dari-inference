"""Dari Link contracts.

Most are internal: the storage the routing gateway's Link runs on, under
``/internal/link``. The rest are the public ones the Dari app's app
registration uses under ``/v1/organizations/{organization_id}/link``.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .credentials import SubscriptionOAuthProvider

_ID = Field(min_length=1, max_length=255)
_OPTIONAL_ID = Field(default=None, min_length=1, max_length=255)
_SECRET = Field(min_length=1, max_length=4096)
_OPTIONAL_SECRET = Field(default=None, min_length=1, max_length=4096)
_URI = Field(min_length=1, max_length=2048)
# Secrets arrive as their SHA-256; times are epoch milliseconds.
_HASH = Field(min_length=64, max_length=64)
_MILLISECONDS = Field(ge=0)


class LinkApiKeyPayload(BaseModel):
    """A request made with the user's own Dari key."""

    model_config = ConfigDict(extra="forbid")

    api_key: str = _SECRET


class LinkAppRegisterPayload(BaseModel):
    """Store an app the gateway registered: owned by the key's organization,
    or open (RFC 7591) without one."""

    model_config = ConfigDict(extra="forbid")

    client_id: str = _ID
    name: str = Field(min_length=1, max_length=100)
    redirect_uris: list[str] = Field(min_length=1, max_length=10)
    # SHA-256 of a confidential client's secret; null for a public client.
    client_secret_hash: str | None = Field(default=None, min_length=64, max_length=64)
    api_key: str | None = _OPTIONAL_SECRET


class LinkAppLookupPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: str = _ID


class LinkBudgetEntry(BaseModel):
    """The most tokens the app may use in a rolling window, across the grant."""

    model_config = ConfigDict(extra="forbid")

    window_minutes: int = Field(gt=0)
    max_tokens: int = Field(gt=0)


class LinkLimitEntry(BaseModel):
    """A grant's limit on one of its plans or keys: for a plan, the share of
    its quota, in percent, past which the grant stops using it; for a key, the
    most the grant may spend on it a calendar month, in US dollars. Exactly
    one is set."""

    model_config = ConfigDict(extra="forbid")

    credential_id: str = _ID
    max_percent: float | None = Field(default=None, gt=0, le=100)
    monthly_usd: float | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _one_limit(self) -> "LinkLimitEntry":
        if (self.max_percent is None) == (self.monthly_usd is None):
            raise ValueError("Set exactly one of max_percent and monthly_usd.")
        return self


class LinkAppBody(BaseModel):
    client_id: str
    name: str
    redirect_uris: list[str]
    confidential: bool


class LinkUsageWindowBody(BaseModel):
    minutes: int
    utilization: float
    resets_at: datetime
    model_family: Literal["fable"] | None = None


class LinkSubscriptionBody(BaseModel):
    """One of a user's plans: a subscription, or a provider API key."""

    id: str
    # The plan's kind: a subscription's, such as ``openai_codex``, or
    # ``api_key``.
    kind: str
    # A subscription's kind, or the provider an API key is for.
    provider: str
    name: str
    label: str | None
    account_email: str | None
    # When the plan is held at its usage limit, the time the hold ends.
    unavailable_until: datetime | None
    # Quota windows the plan last reported; empty when none are stored.
    usage: list[LinkUsageWindowBody] = Field(default_factory=list)


class LinkPlansResponseBody(BaseModel):
    plans: list[LinkSubscriptionBody]


class LinkGrantBody(BaseModel):
    id: str
    client_id: str
    # The app's name, or a personal endpoint's own.
    app_name: str
    user_id: str
    credential_ids: list[str]
    created_at: datetime
    budget: list[LinkBudgetEntry] = Field(default_factory=list)
    limits: list[LinkLimitEntry] = Field(default_factory=list)


class LinkGrantsResponseBody(BaseModel):
    grants: list[LinkGrantBody]


class LinkGrantResponseBody(BaseModel):
    # Null for an unknown or revoked grant.
    grant: LinkGrantBody | None


class LinkGrantRevokeResponseBody(BaseModel):
    revoked: bool


class LinkGrantUpdateResponseBody(BaseModel):
    updated: bool


class LinkAppRecordBody(LinkAppBody):
    # SHA-256 of a confidential client's secret; null for a public client.
    client_secret_hash: str | None


class LinkAppRecordResponseBody(BaseModel):
    # Null for an unknown or disabled app.
    app: LinkAppRecordBody | None


class LinkCodeRedeemPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code_hash: str = _HASH
    client_id: str = _ID
    redirect_uri: str = _URI
    # The S256 challenge of the code verifier the client presented.
    code_challenge: str = Field(min_length=43, max_length=43)
    # The grant's first tokens, stored in the same step.
    tokens: list["LinkTokenIssueBody"] = Field(min_length=1, max_length=2)
    now: int = _MILLISECONDS


class LinkCodeRedeemResponseBody(BaseModel):
    # Null when no live grant's unexpired code matches.
    grant_id: str | None


class LinkTokenHashPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token_hash: str = _HASH


class LinkPinBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str = Field(min_length=1, max_length=200)
    thinking: str | None = Field(default=None, min_length=1, max_length=32)


LinkTokenKind = Literal["access", "refresh", "child", "key"]


class LinkTokenRecordBody(BaseModel):
    kind: LinkTokenKind
    expires_at: int | None
    rotated_at: int | None
    # A child token's models; null for any other token.
    pins: list[LinkPinBody] | None
    tags: dict[str, str] | None
    grant_id: str
    client_id: str
    credential_ids: list[str]
    budget: list[LinkBudgetEntry]
    limits: list[LinkLimitEntry]
    revoked_at: int | None
    revoked_by: str | None
    # False once the grant's user left its organization.
    usable: bool


class LinkTokenRecordResponseBody(BaseModel):
    token: LinkTokenRecordBody | None


class LinkTokenIssueBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token_hash: str = _HASH
    kind: LinkTokenKind
    expires_at: int | None = Field(default=None, ge=0)
    pins: list[LinkPinBody] | None = Field(default=None, min_length=1, max_length=16)
    tags: dict[str, str] | None = Field(default=None, max_length=32)


class LinkTokensIssuePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    grant_id: str = _ID
    tokens: list[LinkTokenIssueBody] = Field(min_length=1, max_length=2)
    # The refresh token to mark rotated in the same step.
    rotate: str | None = Field(default=None, min_length=64, max_length=64)
    now: int = _MILLISECONDS
    # The grant's tokens that expired, or were rotated (except refresh
    # tokens), before this go.
    forget_before: int = _MILLISECONDS


class LinkTokensIssueResponseBody(BaseModel):
    result: Literal["ok", "race", "revoked"]


class LinkGrantIdPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    grant_id: str = _ID


class LinkGrantEndPayload(LinkGrantIdPayload):
    by: Literal["user", "app", "reuse_detected"]
    now: int = _MILLISECONDS


class LinkUsageRecordsPayload(LinkGrantIdPayload):
    # Inclusive lower and exclusive upper bound on when a request was received.
    since: datetime | None = None
    until: datetime | None = None
    # Only the request the gateway answered with this ``X-Request-Id``.
    request_id: str | None = Field(default=None, min_length=1, max_length=200)


class LinkUsageRecordBody(BaseModel):
    status: str
    model: str | None
    thinking: str | None
    tags: dict[str, str]
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int


class LinkUsageRecordsResponseBody(BaseModel):
    records: list[LinkUsageRecordBody]


class LinkManagerResponseBody(BaseModel):
    user_id: str


class LinkGrantsListPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Null lists every user's grants.
    user_id: str | None = _OPTIONAL_ID


class LinkGrantSavePayload(BaseModel):
    """Insert a grant, or with ``grant_id`` update that one in place."""

    model_config = ConfigDict(extra="forbid")

    grant_id: str | None = _OPTIONAL_ID
    user_id: str = _ID
    client_id: str = _ID
    redirect_uri: str = _URI
    code_hash: str = _HASH
    code_challenge: str = Field(min_length=43, max_length=43)
    code_expires_at: int = _MILLISECONDS
    credential_ids: list[str] = Field(min_length=1, max_length=50)
    budget: list[LinkBudgetEntry] = Field(default_factory=list, max_length=8)
    limits: list[LinkLimitEntry] = Field(default_factory=list, max_length=50)
    now: int = _MILLISECONDS


class LinkGrantSaveResponseBody(BaseModel):
    # Null when the grant to update is not the user's live grant for the app.
    grant_id: str | None


class LinkGrantUpdatePayload(LinkGrantIdPayload):
    """Omitted fields are unchanged; an empty budget or limits removes them."""

    credential_ids: list[str] | None = Field(default=None, max_length=50)
    budget: list[LinkBudgetEntry] | None = Field(default=None, max_length=8)
    limits: list[LinkLimitEntry] | None = Field(default=None, max_length=50)
    # A personal endpoint's name.
    name: str | None = Field(default=None, min_length=1, max_length=120)


class LinkEndpointCreatePayload(BaseModel):
    """Store a personal endpoint: a live grant of the built-in personal app in
    the user's personal organization, with its key, in one step."""

    model_config = ConfigDict(extra="forbid")

    user_id: str = _ID
    name: str = Field(min_length=1, max_length=120)
    credential_ids: list[str] = Field(min_length=1, max_length=50)
    limits: list[LinkLimitEntry] = Field(default_factory=list, max_length=50)
    key: LinkTokenIssueBody
    now: int = _MILLISECONDS


class LinkBudgetUsesPayload(LinkGrantIdPayload):
    since: int = _MILLISECONDS


class LinkBudgetUseBody(BaseModel):
    at: int
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    # What the request cost in US dollars (a plan's at API prices), and the
    # plan or key that served it; null for requests from before they were kept.
    cost_usd: float | None = None
    credential_id: str | None = None


class LinkBudgetUsesResponseBody(BaseModel):
    uses: list[LinkBudgetUseBody]


class LinkUserIdPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = _ID


class LinkPlansByIdPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    credential_ids: list[str] = Field(max_length=200)


class LinkPlanRemovePayload(LinkUserIdPayload):
    credential_id: str = _ID


class LinkPlanRemoveResponseBody(BaseModel):
    removed: bool


class LinkKeyAddPayload(BaseModel):
    """Store one of a user's provider API keys."""

    model_config = ConfigDict(extra="forbid")

    user_id: str = _ID
    provider: str = Field(min_length=1, max_length=120)
    api_key: str = _SECRET


class LinkPlanStoredBody(BaseModel):
    # Both null while a device-code approval is still pending.
    user_id: str | None
    credential_id: str | None


class LinkConnectStartPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: SubscriptionOAuthProvider


class LinkConnectStartResponseBody(BaseModel):
    # The encrypted flow state the gateway hands back to complete.
    session: str
    authorization_url: str
    user_code: str | None


class LinkConnectCompletePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = _ID
    session: str = Field(min_length=1)
    # Empty for a device-code flow.
    authorization_response: str = ""


class LinkSignInRedeemPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticket: str = _SECRET


class LinkSignInBody(BaseModel):
    user_id: str
    # The Link pages' state the user signed in for.
    state: str
    # Epoch milliseconds.
    issued_at: int


class LinkSignInRedeemResponseBody(BaseModel):
    # Null for anything that is not a sign-in ticket.
    sign_in: LinkSignInBody | None


# Public: sign-in to the Link pages, and app registration, on the Dari app.


class LinkSignInTicketPayload(BaseModel):
    """The signed-in user asks for a ticket for the Link pages' state."""

    model_config = ConfigDict(extra="forbid")

    state: str = _ID


class LinkSignInTicketBody(BaseModel):
    ticket: str


class LinkAppRegisterPublicPayload(BaseModel):
    """An organization admin registers an app."""

    model_config = ConfigDict(extra="forbid")

    # The gateway checks these, as every registration does.
    name: str
    redirect_uris: list[str]
    confidential: bool = False


class LinkRegisteredAppBody(LinkAppBody):
    created_at: datetime
    # Set once the app is disabled: it is refused consent and tokens.
    disabled_at: datetime | None = None
    # Returned once, when a confidential app is registered or its secret
    # rotated.
    client_secret: str | None = None


class LinkAppDisableResponseBody(BaseModel):
    client_id: str
    disabled: bool


class LinkRegisteredAppsResponseBody(BaseModel):
    apps: list[LinkRegisteredAppBody]


class LinkConnectionPlanBody(BaseModel):
    # A subscription's kind, such as ``openai_codex``, or ``api_key``.
    kind: str
    # A subscription's kind, or the provider an API key is for.
    provider: str
    # The user's name for it, else its account; as the app's grant shows it.
    label: str | None


class LinkConnectionBody(BaseModel):
    """One user's live connection to one of the organization's apps."""

    grant_id: str
    client_id: str
    app_name: str
    connected_at: datetime
    plans: list[LinkConnectionPlanBody]
    requests: int
    # Input + output + cache read + cache write.
    tokens: int
    last_used_at: datetime | None


class LinkConnectionsResponseBody(BaseModel):
    # The newest connections, at most the route's limit.
    connections: list[LinkConnectionBody]
    # Every live connection, shown or not, and what they all used.
    total: int
    requests: int
    tokens: int
