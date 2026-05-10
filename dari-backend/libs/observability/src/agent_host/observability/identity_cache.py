"""Per-process TTL cache tracking which distinct IDs were recently identified.

PostHog's server-side `identify` / `group_identify` are idempotent but cost a
DB fetch on the caller side to load fresh user/org properties. Gating those
calls behind this cache lets the auth dependency run on every request without
hammering the database.

Races are harmless — a second identify call for the same ID is idempotent —
so this intentionally uses unlocked dicts.
"""

from __future__ import annotations

import time

_DEFAULT_TTL_SECONDS = 300.0

_user_expirations: dict[str, float] = {}
_organization_expirations: dict[str, float] = {}


def should_identify_user(
    user_id: str, *, ttl_seconds: float = _DEFAULT_TTL_SECONDS
) -> bool:
    """Return True (and extend the TTL) when the user hasn't been identified recently."""
    return _claim(_user_expirations, user_id, ttl_seconds)


def should_identify_organization(
    organization_id: str, *, ttl_seconds: float = _DEFAULT_TTL_SECONDS
) -> bool:
    """Return True (and extend the TTL) when the org hasn't been identified recently."""
    return _claim(_organization_expirations, organization_id, ttl_seconds)


def reset() -> None:
    """Clear all cached expirations. Intended for tests."""
    _user_expirations.clear()
    _organization_expirations.clear()


def _claim(store: dict[str, float], key: str, ttl_seconds: float) -> bool:
    now = time.monotonic()
    expires_at = store.get(key)
    if expires_at is not None and expires_at > now:
        return False
    store[key] = now + ttl_seconds
    return True
