"""Dari Link contracts: the grant fields resolve takes, and the app
registration routes under ``/v1/organizations/{organization_id}/link``.

Link's storage is the routing service's, which reads and writes Postgres.
"""

from datetime import date, datetime
from decimal import Decimal

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field


_ID = Field(min_length=1, max_length=255)


class LinkAppBody(BaseModel):
    client_id: str
    name: str
    redirect_uris: list[str]
    confidential: bool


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


class LinkAppUpdatePayload(BaseModel):
    """An organization admin renames an app or changes its redirect URIs."""

    model_config = ConfigDict(extra="forbid")

    # The gateway checks these, as it checks a registration.
    name: str | None = None
    redirect_uris: list[str] | None = None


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


class LinkUsageCountBody(BaseModel):
    requests: int
    # Input + output + cache read + cache write.
    tokens: int
    # What the requests cost at API prices, whoever's plan served them.
    cost_usd: float
    # The connections that sent them.
    users: int


class LinkUsageDayBody(LinkUsageCountBody):
    # A UTC day.
    day: date


class LinkUsageModelBody(LinkUsageCountBody):
    model: str | None


class LinkUsageBody(BaseModel):
    """What requests used over the last 30 UTC days, today included."""

    since: date
    total: LinkUsageCountBody
    # Every day of the window, oldest first.
    days: list[LinkUsageDayBody]
    # Most requests first.
    models: list[LinkUsageModelBody]


class LinkAppUsageBody(LinkUsageBody):
    """What one app's connections used lately, disconnected ones included."""

    # The app's live connections.
    connections: int


class LinkConnectionPlanUsageBody(LinkConnectionPlanBody):
    # What the connection used on this plan over the usage window.
    usage: LinkUsageCountBody
    # The user's limit on it for the app, if any: a share of a plan's usage,
    # or dollars a calendar month on an API key.
    limit_percent: float | None
    monthly_limit_usd: float | None


class LinkBudgetWindowBody(BaseModel):
    window_minutes: int
    max_tokens: int


class LinkConnectionDetailBody(LinkConnectionBody):
    """One user's live connection, and what it used lately."""

    plans: list[LinkConnectionPlanUsageBody]  # type: ignore[assignment]
    # The most tokens the user lets the app use per rolling window.
    budget: list[LinkBudgetWindowBody] | None
    usage: LinkUsageBody


# Billing: the organization pays each month for every user connected to its
# apps, counted once however many plans or accounts they connected.


class LinkBillingSubscriptionBody(BaseModel):
    # Stripe's subscription status, such as "active" or "past_due".
    status: str
    cancel_at_period_end: bool
    current_period_start: datetime | None
    current_period_end: datetime | None


class LinkBillingMonthBody(BaseModel):
    # The UTC calendar month, as its first day.
    month: date
    users: int


class LinkBillingBody(BaseModel):
    price_per_user_usd: Decimal
    # The users each month that are not charged for.
    free_users: int
    # None until the organization adds a card.
    subscription: LinkBillingSubscriptionBody | None
    # The users billed for so far: those connected at any point since
    # ``since``, the period's start, or the month's when not subscribed.
    since: datetime
    users: int
    # What those users cost beyond the free ones.
    estimated_usd: Decimal
    # The users of each recent UTC calendar month, oldest first, this one last.
    months: list[LinkBillingMonthBody]


class LinkBillingCheckoutPayload(BaseModel):
    """Where Stripe Checkout returns the admin, paid or not."""

    model_config = ConfigDict(extra="forbid")

    success_url: AnyHttpUrl
    cancel_url: AnyHttpUrl


class LinkBillingCheckoutBody(BaseModel):
    checkout_url: str
