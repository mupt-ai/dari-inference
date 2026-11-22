"""HTTP transport schemas for auth bootstrap routes."""

from __future__ import annotations

from pydantic import BaseModel


class AuthConfigResponseBody(BaseModel):
    """Browser-login bootstrap configuration for web and CLI clients."""

    supabase_url: str
    supabase_publishable_key: str
    providers: list[str]
    web_app_url: str | None = None
