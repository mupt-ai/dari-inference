"""Dari Link contracts.

Most are internal, between the routing gateway and the API. The rest are the
public ones the Dari app's consent page, Connected Apps list, and app
registration use under ``/v1/organizations/{organization_id}/link``.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

_ID = Field(min_length=1, max_length=255)
_SECRET = Field(min_length=1, max_length=4096)
_OPTIONAL_SECRET = Field(default=None, min_length=1, max_length=4096)
_URI = Field(min_length=1, max_length=2048)


class LinkApiKeyPayload(BaseModel):
    """A request made with the user's own Dari key."""

    model_config = ConfigDict(extra="forbid")

    api_key: str = _SECRET


class LinkClientPayload(BaseModel):
    """A request from an app; a confidential one sends its secret."""

    model_config = ConfigDict(extra="forbid")

    client_id: str = _ID
    client_secret: str | None = _OPTIONAL_SECRET


class LinkAppRegisterPayload(BaseModel):
    """An app registration: as the key's user, or open (RFC 7591) without one."""

    model_config = ConfigDict(extra="forbid")

    api_key: str | None = _OPTIONAL_SECRET
    name: str = Field(min_length=1, max_length=100)
    redirect_uris: list[str] = Field(min_length=1, max_length=10)
    # A confidential client gets a secret, returned this once.
    confidential: bool = False


class LinkAppLookupPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: str = _ID


class LinkBudgetEntry(BaseModel):
    """The most tokens the app may use in a rolling window, across the grant."""

    model_config = ConfigDict(extra="forbid")

    # Five hours or one week.
    window_minutes: Literal[300, 10080]
    max_tokens: int = Field(gt=0)


class LinkCodeExchangePayload(LinkClientPayload):
    code: str = _SECRET
    redirect_uri: str = _URI
    # The S256 challenge of the verifier the client presented.
    code_challenge: str = Field(min_length=43, max_length=43)


class LinkRefreshPayload(LinkClientPayload):
    refresh_token: str = _SECRET


class LinkChildModel(BaseModel):
    """One model a child token serves, at ``thinking`` when pinned."""

    model_config = ConfigDict(extra="forbid")

    model: str = Field(min_length=1, max_length=200)
    thinking: str | None = Field(default=None, min_length=1, max_length=32)


class LinkTokenExchangePayload(LinkClientPayload):
    """RFC 8693: trade the grant's access token for a one-model child token."""

    subject_token: str = _SECRET
    models: list[LinkChildModel] = Field(min_length=1, max_length=16)
    expires_in: int = Field(ge=60, le=12 * 60 * 60)
    tags: dict[str, str] = Field(default_factory=dict, max_length=32)


class LinkGrantRevokePayload(LinkApiKeyPayload):
    grant_id: str = _ID


class LinkGrantBudgetPayload(LinkApiKeyPayload):
    """Replace one of the user's grants' budget; an empty list removes it."""

    grant_id: str = _ID
    budget: list[LinkBudgetEntry] = Field(max_length=2)


class LinkAccessTokenPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    access_token: str = _SECRET


class LinkTokenRevokePayload(LinkClientPayload):
    """RFC 7009: the client revokes the grant one of its tokens belongs to."""

    token: str = _SECRET


class LinkAppBody(BaseModel):
    client_id: str
    name: str
    redirect_uris: list[str]
    confidential: bool


class LinkAppRegisteredBody(LinkAppBody):
    client_secret: str | None = None


class LinkAppLookupResponseBody(BaseModel):
    app: LinkAppBody | None


class LinkUsageWindowBody(BaseModel):
    minutes: int
    utilization: float
    resets_at: datetime


class LinkBudgetStandingBody(BaseModel):
    window_minutes: int
    max_tokens: int
    used_tokens: int
    # At the cap: when enough of the window rolls off to be under it.
    resets_at: datetime | None


class LinkSubscriptionBody(BaseModel):
    """One of a user's plans: a subscription, or a provider API key."""

    id: str
    # The plan's kind: a subscription's, such as ``openai_codex``, or
    # ``api_key``.
    kind: str
    # What to call it on screen: "ChatGPT", or a key's provider, "OpenRouter".
    title: str
    # A subscription's kind, or the provider an API key is for.
    provider: str
    name: str
    label: str | None
    account_email: str | None
    # When the plan is held at its usage limit, the time the hold ends.
    unavailable_until: datetime | None
    # Quota windows the plan last reported; empty when none are stored.
    usage: list[LinkUsageWindowBody] = Field(default_factory=list)


class LinkCodeResponseBody(BaseModel):
    code: str


class LinkTokensResponseBody(BaseModel):
    access_token: str
    refresh_token: str
    expires_in: int


class LinkChildTokenResponseBody(BaseModel):
    access_token: str
    expires_in: int
    grant_id: str


class LinkGrantBody(BaseModel):
    id: str
    client_id: str
    app_name: str
    credential_ids: list[str]
    created_at: datetime
    budget: list[LinkBudgetEntry] = Field(default_factory=list)
    # False: the grant's requests are stored with zero data retention.
    save_history: bool


class LinkGrantsResponseBody(BaseModel):
    grants: list[LinkGrantBody]


class LinkGrantRevokeResponseBody(BaseModel):
    revoked: bool


class LinkGrantUpdateResponseBody(BaseModel):
    updated: bool


class LinkGrantUserBody(BaseModel):
    """The Dari account that approved a grant."""

    email: str
    name: str | None


class LinkGrantDetailBody(BaseModel):
    id: str
    client_id: str
    app_name: str
    created_at: datetime
    subscriptions: list[LinkSubscriptionBody]
    # Each budget window as it stands.
    budget: list[LinkBudgetStandingBody] = Field(default_factory=list)
    user: LinkGrantUserBody | None = None


class LinkGrantLookupResponseBody(BaseModel):
    grant: LinkGrantDetailBody | None


class LinkUsageQueryPayload(LinkAccessTokenPayload):
    """What a grant's requests used: every tag must match; received in [since, until)."""

    tags: dict[str, str] = Field(default_factory=dict, max_length=32)
    since: datetime | None = None
    until: datetime | None = None
    # Also total by this tag's values.
    group_by_tag: str | None = Field(default=None, min_length=1, max_length=64)
    # Only this request: the gateway's ``X-Request-Id`` for it.
    request_id: str | None = Field(default=None, min_length=1, max_length=200)


class LinkUsageTotalsBody(BaseModel):
    requests: int
    # Requests the provider or Dari failed; they count in ``requests`` too.
    errors: int
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int


class LinkModelUsageBody(LinkUsageTotalsBody):
    model: str
    thinking: str | None


class LinkTagUsageBody(LinkUsageTotalsBody):
    value: str | None


class LinkUsageBody(LinkUsageTotalsBody):
    by_model: list[LinkModelUsageBody]
    # With ``group_by_tag``: one entry per value of the tag.
    by_tag: list[LinkTagUsageBody] | None = None


class LinkUsageResponseBody(BaseModel):
    # None for a token that is not a grant's.
    usage: LinkUsageBody | None


# Public: the Dari app's consent page, Connected Apps, and app registration.

LinkPlanAudience = Literal["any_app", "claude_code", "muse_code"]


class LinkConsentPlanBody(LinkSubscriptionBody):
    """One of the user's plans the app asked to connect."""

    # Who the plan serves: any app, or only an app that runs that client.
    serves: LinkPlanAudience
    # False when the plan serves only a client the app does not run.
    usable: bool


class LinkConsentAppBody(BaseModel):
    client_id: str
    name: str
    # The host the user is sent back to.
    redirect_host: str


class LinkConsentGrantBody(BaseModel):
    """Update mode: the grant the request changes, as it stands."""

    id: str
    credential_ids: list[str]
    budget: list[LinkBudgetEntry] = Field(default_factory=list)
    save_history: bool


class LinkKeyProviderBody(BaseModel):
    """A model provider or gateway whose API key the user may add."""

    id: str
    name: str


class LinkConsentResponseBody(BaseModel):
    """What the consent page shows for one authorization request."""

    app: LinkConsentAppBody
    # The user's subscriptions and API keys the app asked for.
    plans: list[LinkConsentPlanBody]
    # The kinds of subscription the app can use that the user may connect.
    connectable: list[str]
    # The providers the user may add an API key for.
    key_providers: list[LinkKeyProviderBody]
    # Set in update mode.
    grant: LinkConsentGrantBody | None = None


class LinkConsentApprovePayload(BaseModel):
    """The signed-in user approves an authorization request."""

    model_config = ConfigDict(extra="forbid")

    client_id: str = _ID
    redirect_uri: str = _URI
    code_challenge: str = Field(min_length=43, max_length=43)
    credential_ids: list[str] = Field(min_length=1, max_length=50)
    budget: list[LinkBudgetEntry] = Field(default_factory=list, max_length=2)
    # The clients the app says it runs, the plan kinds it asked to connect,
    # and the providers whose API keys it asked for.
    clients: list[str] = Field(default_factory=list, max_length=16)
    plans: list[str] = Field(default_factory=list, max_length=16)
    key_providers: list[str] = Field(default_factory=list, max_length=16)
    # Update mode: change this grant of the user's for the app in place.
    grant_id: str | None = Field(default=None, min_length=1, max_length=64)
    # False: every request the grant serves is stored with zero data
    # retention. True: stored like the user's own traffic.
    save_history: bool = False


class LinkKeyAddPayload(BaseModel):
    """The signed-in user adds one of their own provider API keys."""

    model_config = ConfigDict(extra="forbid")

    provider: str = Field(min_length=1, max_length=120)
    api_key: str = _SECRET


class LinkPlanRemoveResponseBody(BaseModel):
    id: str
    removed: bool


class LinkGrantHistoryPayload(BaseModel):
    """Choose whether a grant's requests keep their content."""

    model_config = ConfigDict(extra="forbid")

    save_history: bool


class LinkGrantPlanBody(BaseModel):
    id: str
    kind: str
    title: str
    provider: str
    label: str | None
    account_email: str | None


class LinkConnectedAppBody(BaseModel):
    """One of the user's grants, with the plans it shares and what it used."""

    id: str
    client_id: str
    app_name: str
    credential_ids: list[str]
    created_at: datetime
    # Each budget window as it stands.
    budget: list[LinkBudgetStandingBody] = Field(default_factory=list)
    # False: the grant's requests are stored with zero data retention.
    save_history: bool
    plans: list[LinkGrantPlanBody]
    usage: LinkUsageTotalsBody


class LinkConnectedAppsResponseBody(BaseModel):
    grants: list[LinkConnectedAppBody]


class LinkAppRegisterPublicPayload(BaseModel):
    """An organization admin registers an app."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    redirect_uris: list[str] = Field(min_length=1, max_length=10)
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


class LinkGrantBudgetPublicPayload(BaseModel):
    """Replace a grant's budget; an empty list removes it."""

    model_config = ConfigDict(extra="forbid")

    budget: list[LinkBudgetEntry] = Field(max_length=2)
