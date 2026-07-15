"""HTTP helpers shared by OAuth connections."""

from __future__ import annotations

import asyncio
import json
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from ..subscription_oauth import SubscriptionOAuthProviderError


async def post_json(
    url: str,
    payload: dict[str, Any],
    *,
    operation: str,
) -> dict[str, Any]:
    return await asyncio.to_thread(
        request_json,
        url,
        json.dumps(payload).encode("utf-8"),
        "application/json",
        operation,
    )


async def post_form(
    url: str,
    payload: dict[str, str],
    *,
    operation: str,
) -> dict[str, Any]:
    return await asyncio.to_thread(
        request_json,
        url,
        urlencode(payload).encode("utf-8"),
        "application/x-www-form-urlencoded",
        operation,
    )


def request_json(
    url: str,
    data: bytes,
    content_type: str,
    operation: str,
) -> dict[str, Any]:
    request = Request(
        url,
        data=data,
        method="POST",
        headers={
            "Accept": "application/json",
            "Content-Type": content_type,
            "User-Agent": "Dari/1.0",
        },
    )
    try:
        with urlopen(request, timeout=30) as response:  # noqa: S310 - caller fixes URLs
            raw = response.read()
    except HTTPError as exc:
        exc.read()
        raise SubscriptionOAuthProviderError(
            f"{operation} failed with provider status {exc.code}."
        ) from exc
    except (TimeoutError, URLError) as exc:
        raise SubscriptionOAuthProviderError(
            f"{operation} could not reach the provider."
        ) from exc
    try:
        decoded = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise SubscriptionOAuthProviderError(
            f"{operation} returned an invalid response."
        ) from exc
    if not isinstance(decoded, dict):
        raise SubscriptionOAuthProviderError(
            f"{operation} returned an invalid response."
        )
    return decoded
