"""Dari Link contracts: the grant fields resolve takes, and the app
registration routes under ``/v1/organizations/{organization_id}/link``.

Link's storage is the routing service's, which reads and writes Postgres.
"""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


_ID = Field(min_length=1, max_length=255)


class LinkAppBody(BaseModel):
    client_id: str
    name: str
    redirect_uris: list[str]
    confidential: bool


class LinkPinBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str = Field(min_length=1, max_length=200)
    thinking: str | None = Field(default=None, min_length=1, max_length=32)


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
