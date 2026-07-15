"""Token payload helpers shared by OAuth connections."""

import json
from typing import Any

from ..subscription_oauth import SubscriptionOAuthProviderError
from .encoding import url_safe_base64_decode


def required_string(payload: dict[str, Any], name: str) -> str:
    value = payload.get(name)
    if not isinstance(value, str) or not value:
        raise SubscriptionOAuthProviderError(
            "Subscription OAuth provider returned an incomplete response."
        )
    return value


def positive_int(value: Any, *, default: int | None) -> int:
    if isinstance(value, str):
        try:
            value = int(value)
        except ValueError:
            value = None
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    if default is not None:
        return default
    raise SubscriptionOAuthProviderError(
        "Subscription OAuth provider returned an incomplete response."
    )


def jwt_payload(token: str) -> dict[str, Any] | None:
    parts = token.split(".")
    if len(parts) != 3:
        return None
    try:
        payload = json.loads(url_safe_base64_decode(parts[1]))
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    return payload
