"""Test doubles for saving organization credentials."""

from __future__ import annotations


class StaticProviderKeyChecker:
    """Reject exactly the given keys and record every key checked."""

    def __init__(self, rejected: frozenset[str] = frozenset()) -> None:
        self.rejected = rejected
        self.checked: list[tuple[str, str]] = []

    async def rejects(self, *, provider: str, key: str) -> bool:
        self.checked.append((provider, key))
        return key in self.rejected
