"""HTTP transport schemas for auth bootstrap routes."""

from __future__ import annotations

from pydantic import BaseModel


class AuthConfigResponseBody(BaseModel):
    """Browser-login bootstrap configuration for the CLI."""

    supabase_url: str
    supabase_publishable_key: str
    providers: list[str]
