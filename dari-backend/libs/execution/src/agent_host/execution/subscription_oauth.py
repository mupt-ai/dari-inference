"""Provider-neutral subscription OAuth dispatch."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, Protocol

from agent_host.contracts import (
    SubscriptionOAuthAuthorization,
    SubscriptionOAuthCredential,
    SubscriptionOAuthProvider,
)


class SubscriptionOAuthProviderError(RuntimeError):
    """A provider rejected or failed a subscription OAuth operation."""

    def __init__(
        self,
        message: str,
        *,
        error_code: str | None = None,
        status: int | None = None,
        detail: str | None = None,
    ) -> None:
        super().__init__(message)
        # The provider's OAuth `error` code, such as `authorization_pending`.
        self.error_code = error_code
        # The provider's HTTP status and its own error message, when it gave one.
        self.status = status
        self.detail = detail


class SubscriptionOAuthConnection(Protocol):
    """One provider's subscription OAuth implementation."""

    provider: SubscriptionOAuthProvider

    async def start(self) -> SubscriptionOAuthAuthorization:
        """Start an authorization flow."""

    async def complete(
        self,
        *,
        flow_payload: dict[str, Any],
        authorization_response: str,
    ) -> SubscriptionOAuthCredential:
        """Complete an authorization flow."""

    async def refresh(
        self,
        credential: SubscriptionOAuthCredential,
    ) -> SubscriptionOAuthCredential:
        """Refresh an existing credential."""


class SubscriptionOAuthClient:
    """Dispatch subscription OAuth operations to provider connections."""

    def __init__(self, connections: Iterable[SubscriptionOAuthConnection]) -> None:
        self._connections: dict[
            SubscriptionOAuthProvider,
            SubscriptionOAuthConnection,
        ] = {}
        for connection in connections:
            if connection.provider in self._connections:
                raise ValueError(
                    f"Duplicate subscription OAuth provider {connection.provider!r}."
                )
            self._connections[connection.provider] = connection

    async def start(
        self,
        provider: SubscriptionOAuthProvider,
    ) -> SubscriptionOAuthAuthorization:
        return await self._connection(provider).start()

    async def complete(
        self,
        provider: SubscriptionOAuthProvider,
        *,
        flow_payload: dict[str, Any],
        authorization_response: str,
    ) -> SubscriptionOAuthCredential:
        return await self._connection(provider).complete(
            flow_payload=flow_payload,
            authorization_response=authorization_response,
        )

    async def refresh(
        self,
        credential: SubscriptionOAuthCredential,
    ) -> SubscriptionOAuthCredential:
        return await self._connection(credential.provider).refresh(credential)

    def _connection(
        self,
        provider: SubscriptionOAuthProvider,
    ) -> SubscriptionOAuthConnection:
        connection = self._connections.get(provider)
        if connection is None:
            raise ValueError(f"Unsupported subscription OAuth provider {provider!r}.")
        return connection
