"""Authorization response and PKCE helpers for OAuth connections."""

import hashlib
import secrets
from urllib.parse import parse_qs, urlparse

from .encoding import url_safe_base64


def generate_pkce_pair() -> tuple[str, str]:
    verifier = random_url_safe(32)
    challenge = url_safe_base64(hashlib.sha256(verifier.encode()).digest())
    return verifier, challenge


def random_url_safe(size: int) -> str:
    return url_safe_base64(secrets.token_bytes(size))


def parse_authorization_response(value: str) -> tuple[str, str | None]:
    normalized = value.strip()
    try:
        parsed = urlparse(normalized)
        if parsed.scheme and parsed.netloc:
            query = parse_qs(parsed.query)
            code = query.get("code", [None])[0]
            state = query.get("state", [None])[0]
            if isinstance(code, str) and code:
                return code, state if isinstance(state, str) and state else None
    except ValueError:
        pass
    if "#" in normalized:
        code, state = normalized.split("#", 1)
        if code:
            return code, state or None
    if "code=" in normalized:
        query = parse_qs(normalized)
        code = query.get("code", [None])[0]
        state = query.get("state", [None])[0]
        if isinstance(code, str) and code:
            return code, state if isinstance(state, str) and state else None
    if normalized:
        return normalized, None
    raise ValueError("Authorization code or redirect URL is required.")
