"""Path-bound Google OIDC authentication for billing task handlers."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
import secrets

from google.auth.transport.requests import Request as GoogleAuthRequest
from google.oauth2 import id_token


_GOOGLE_ISSUERS = frozenset({"accounts.google.com", "https://accounts.google.com"})


class TaskOidcAuthenticationError(RuntimeError):
    """A billing task request did not carry the exact expected identity."""


TokenVerifier = Callable[[str, str], Mapping[str, object]]


def _verify_google_token(token: str, audience: str) -> Mapping[str, object]:
    return id_token.verify_oauth2_token(
        token,
        GoogleAuthRequest(),
        audience=audience,
    )


class BillingTaskOidcVerifier:
    """Verify Google signature plus a path-specific audience and signer email."""

    def __init__(
        self,
        *,
        public_api_base_url: str,
        expected_service_account_email: str,
        token_verifier: TokenVerifier = _verify_google_token,
    ) -> None:
        if not public_api_base_url.startswith("https://"):
            raise ValueError("Billing task OIDC requires an HTTPS public API origin.")
        if public_api_base_url.endswith("/"):
            raise ValueError("Billing task OIDC public API origin must be normalized.")
        if "@" not in expected_service_account_email:
            raise ValueError("Invalid billing task OIDC service-account email.")
        self._public_api_base_url = public_api_base_url
        self._expected_service_account_email = expected_service_account_email
        self._token_verifier = token_verifier

    async def verify(self, authorization: str | None, *, expected_path: str) -> None:
        """Reject everything except the exact signer token minted for this path."""
        token = _bearer_token(authorization)
        if (
            not expected_path.startswith("/")
            or "?" in expected_path
            or "#" in expected_path
        ):
            raise ValueError(
                "Billing task OIDC expected_path must be an absolute path."
            )
        audience = f"{self._public_api_base_url}{expected_path}"
        try:
            claims = await asyncio.to_thread(self._token_verifier, token, audience)
        except Exception as exc:
            raise TaskOidcAuthenticationError(
                "Invalid billing task identity token."
            ) from exc

        issuer = claims.get("iss")
        email = claims.get("email")
        if issuer not in _GOOGLE_ISSUERS:
            raise TaskOidcAuthenticationError("Invalid billing task token issuer.")
        if claims.get("email_verified") is not True:
            raise TaskOidcAuthenticationError(
                "Billing task service-account email is not verified."
            )
        if not isinstance(email, str) or not secrets.compare_digest(
            email,
            self._expected_service_account_email,
        ):
            raise TaskOidcAuthenticationError("Unexpected billing task signer.")


def _bearer_token(authorization: str | None) -> str:
    if authorization is None:
        raise TaskOidcAuthenticationError("Missing billing task identity token.")
    scheme, separator, token = authorization.partition(" ")
    if separator != " " or scheme.lower() != "bearer" or not token or " " in token:
        raise TaskOidcAuthenticationError("Invalid billing task authorization header.")
    return token
