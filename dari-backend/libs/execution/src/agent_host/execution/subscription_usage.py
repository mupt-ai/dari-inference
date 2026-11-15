"""Read OpenCode Go plan usage where its credential lives.

Claude Code, ChatGPT, and Muse Code report usage on the responses the routing
gateway serves. OpenCode Go does not: it reports it from a usage endpoint that
takes the plan's workspace, held here, so the accounts views ask for a fresh
reading when the last one is stale.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import OrganizationCredentialService
from agent_host.contracts import SubscriptionOAuthProvider, SubscriptionUsage
from agent_host.db import OrganizationCredential

from .oauth_connections.opencode import read_go_usage
from .organization_credentials import OrganizationCredentialResolver

logger = logging.getLogger(__name__)

# A read, failed or not, is not repeated within this interval.
READ_INTERVAL = timedelta(minutes=1)

GoUsageReader = Callable[[str, str | None], Awaitable[SubscriptionUsage | None]]


class SubscriptionUsageReader:
    """Refresh the stale usage readings of one user's OpenCode Go plans."""

    def __init__(
        self,
        *,
        resolver: OrganizationCredentialResolver,
        credential_service: OrganizationCredentialService,
        go_usage_reader: GoUsageReader = read_go_usage,
    ) -> None:
        self._resolver = resolver
        self._credential_service = credential_service
        self._read_go_usage = go_usage_reader
        # Reads that recorded nothing (failed, or no running window), so such a
        # plan is not re-read on every listing. A recorded reading stamps the
        # credential itself, which a reconnect clears.
        self._unrecorded_at: dict[str, datetime] = {}

    async def refresh_stale(self, session: AsyncSession, *, user_id: str) -> None:
        """Read each stale plan again; a failed read keeps the last reading."""
        records = (
            await session.scalars(
                select(OrganizationCredential).where(
                    OrganizationCredential.scope == "user",
                    OrganizationCredential.owner_user_id == user_id,
                    OrganizationCredential.credential_kind == "oauth",
                    OrganizationCredential.deleted_at.is_(None),
                    OrganizationCredential.oauth_provider
                    == SubscriptionOAuthProvider.OPENCODE_GO.value,
                )
            )
        ).all()
        read_before = datetime.now(tz=UTC) - READ_INTERVAL
        stale = [
            record.id
            for record in records
            if _observed_before(record, read_before)
            and self._unrecorded_at.get(record.id, read_before) <= read_before
        ]
        for credential_id in stale:
            self._unrecorded_at[credential_id] = datetime.now(tz=UTC)
            try:
                await self._read(session, credential_id, user_id=user_id)
            except Exception:  # noqa: BLE001 - a reading never fails the listing
                logger.warning(
                    "subscription usage read failed",
                    extra={"credential_id": credential_id},
                    exc_info=True,
                )
                await session.rollback()

    async def _read(
        self, session: AsyncSession, credential_id: str, *, user_id: str
    ) -> None:
        # Loaded again: a failed read before this one rolled the session back.
        record = await session.get(OrganizationCredential, credential_id)
        if record is None:
            return
        token, workspace = await self._resolver.subscription_access(session, record)
        # Keep a refreshed token, and hold no row lock over the provider call,
        # which bounds itself.
        await session.commit()
        usage = await self._read_go_usage(token, workspace)
        if usage is None:
            return
        del self._unrecorded_at[credential_id]
        await self._credential_service.record_user_oauth_usage(
            session,
            user_id=user_id,
            credential_id=credential_id,
            utilization=usage.utilization,
            resets_at=usage.resets_at,
            windows=usage.windows,
        )


def _observed_before(record: OrganizationCredential, read_before: datetime) -> bool:
    try:
        observed = datetime.fromisoformat(record.safe_metadata["usage_observed_at"])
    except (KeyError, ValueError):
        return True
    return observed < read_before
