"""Browser auth configuration schemas."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

AuthProvider = Literal["google", "email"]


class AuthConfigResponseBody(BaseModel):
    """Public Supabase browser auth configuration."""

    supabase_url: str
    supabase_publishable_key: str
    providers: list[AuthProvider]
