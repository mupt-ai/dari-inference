"""HTTP helpers shared by OAuth connections."""

from __future__ import annotations

import asyncio
import json
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from ..subscription_oauth import SubscriptionOAuthProviderError


async def get_json(
    url: str,
    *,
    operation: str,
    headers: dict[str, str] | None = None,
    timeout: float = 30,
) -> dict[str, Any]:
    return await asyncio.to_thread(
        request_json, url, None, "application/json", operation, headers, timeout
    )


async def post_json(
    url: str,
    payload: dict[str, Any],
    *,
    operation: str,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    return await asyncio.to_thread(
        request_json,
        url,
        json.dumps(payload).encode("utf-8"),
        "application/json",
        operation,
        headers,
    )


async def post_form(
    url: str,
    payload: dict[str, str],
    *,
    operation: str,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    return await asyncio.to_thread(
        request_json,
        url,
        urlencode(payload).encode("utf-8"),
        "application/x-www-form-urlencoded",
        operation,
        headers,
    )


def request_json(
    url: str,
    data: bytes | None,
    content_type: str,
    operation: str,
    headers: dict[str, str] | None = None,
    timeout: float = 30,
) -> dict[str, Any]:
    request = Request(
        url,
        data=data,
        method="GET" if data is None else "POST",
        headers={
            "Accept": "application/json",
            "Content-Type": content_type,
            "User-Agent": "Dari/1.0",
            **(headers or {}),
        },
    )
    try:
        with urlopen(request, timeout=timeout) as response:  # noqa: S310 - caller fixes URLs
            raw = response.read()
    except HTTPError as exc:
        body = _error_body(exc.read())
        raise SubscriptionOAuthProviderError(
            f"{operation} failed with provider status {exc.code}.",
            error_code=_string(body.get("error")),
            status=exc.code,
            detail=_string(body.get("message")),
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


def _error_body(body: bytes) -> dict[str, Any]:
    """A failed response's JSON object, or an empty one."""
    try:
        decoded = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return {}
    return decoded if isinstance(decoded, dict) else {}


def _string(value: object) -> str | None:
    return value if isinstance(value, str) and value else None
