"""Supabase-backed user JWT verification helpers."""

from __future__ import annotations

import json
from dataclasses import dataclass
from urllib.request import urlopen

import jwt
from jwt import PyJWKClient

from app.settings import Settings

_DISCOVERY_TIMEOUT_SECONDS = 10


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
        # Supabase custom domains proxy GoTrue but don't rewrite the `iss`
        # claim — tokens always carry the raw project URL. The expected
        # issuer is discovered lazily from the OIDC metadata the first time
        # a token is verified, so app startup doesn't block on Supabase.
        self._discovery_url = settings.supabase_openid_configuration_url
        self._issuer: str | None = None
        self._jwks_client = PyJWKClient(settings.supabase_jwks_url)
        # Empty means anyone may sign in; dev sets it to lock itself down.
        self._allowed_emails = {email.lower() for email in settings.allowed_user_emails}

    def verify_access_token(self, token: str) -> VerifiedSupabaseUser:
        """Verify one Supabase access token and extract stable user claims."""
        if self._issuer is None:
            self._issuer = _fetch_issuer(self._discovery_url)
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
        if self._allowed_emails and email.lower() not in self._allowed_emails:
            raise jwt.InvalidTokenError("This environment is restricted.")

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


def _fetch_issuer(discovery_url: str) -> str:
    with urlopen(discovery_url, timeout=_DISCOVERY_TIMEOUT_SECONDS) as response:
        metadata = json.load(response)
    issuer = metadata.get("issuer")
    if not isinstance(issuer, str) or not issuer:
        raise RuntimeError(
            f"Supabase OIDC discovery at {discovery_url} returned no issuer."
        )
    return issuer
