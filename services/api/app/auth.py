"""Supabase-backed user JWT verification helpers."""

from __future__ import annotations

from dataclasses import dataclass

import jwt
from jwt import PyJWKClient

from app.settings import Settings


@dataclass(frozen=True, slots=True)
class VerifiedSupabaseUser:
    """Minimal verified Supabase user claims used by management routes."""

    subject: str
    email: str
    display_name: str | None = None


class SupabaseJwtVerifier:
    """Verify Supabase access tokens against the project's JWKS."""

    def __init__(self, settings: Settings) -> None:
        if not settings.supabase_configured:
            raise RuntimeError("Supabase auth is not configured.")
        self._issuer = settings.supabase_auth_url
        self._jwks_client = PyJWKClient(settings.supabase_jwks_url)

    def verify_access_token(self, token: str) -> VerifiedSupabaseUser:
        """Verify one Supabase access token and extract stable user claims."""
        signing_key = self._jwks_client.get_signing_key_from_jwt(token)
        payload = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256", "ES256", "EdDSA"],
            issuer=self._issuer,
            options={"verify_aud": False},
        )
        subject = payload.get("sub")
        email = payload.get("email")
        if not isinstance(subject, str) or not subject:
            raise jwt.InvalidTokenError("Supabase access token is missing `sub`.")
        if not isinstance(email, str) or not email:
            raise jwt.InvalidTokenError("Supabase access token is missing `email`.")

        display_name = None
        user_metadata = payload.get("user_metadata")
        if isinstance(user_metadata, dict):
            raw_display_name = user_metadata.get("full_name") or user_metadata.get(
                "name"
            )
            if isinstance(raw_display_name, str) and raw_display_name.strip():
                display_name = raw_display_name.strip()

        return VerifiedSupabaseUser(
            subject=subject,
            email=email,
            display_name=display_name,
        )
