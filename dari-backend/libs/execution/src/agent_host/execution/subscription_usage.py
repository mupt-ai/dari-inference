"""Read subscription usage where the credential lives.

The routing gateway records usage from the responses it serves, so a plan
reads as fresh only while it is in use. OpenCode Go never reports it there,
and ChatGPT and Claude Code go stale when idle, so the accounts views ask for
a fresh reading of these plans when the last one is stale. Vercel Token Pass
reports its remaining credit only from the AI Gateway credits endpoint. Plans are read in
parallel, each in its own session, so a listing waits on the slowest provider
rather than all of them in turn. Muse Code has no usage endpoint.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_host.application import OrganizationCredentialService
from agent_host.contracts import SubscriptionOAuthProvider, SubscriptionUsage
from agent_host.db import OrganizationCredential

from .oauth_connections.opencode import read_go_usage
from .oauth_connections.vercel import read_token_pass_usage
from .organization_credentials import OrganizationCredentialResolver

logger = logging.getLogger(__name__)

# A read, failed or not, is not repeated within this interval.
READ_INTERVAL = timedelta(minutes=1)

UsageReader = Callable[[str, str | None], Awaitable[SubscriptionUsage | None]]


class SubscriptionUsageReader:
    """Refresh the stale usage readings of one user's subscriptions."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        resolver: OrganizationCredentialResolver,
        credential_service: OrganizationCredentialService,
        codex_usage_reader: UsageReader,
        claude_usage_reader: UsageReader,
        go_usage_reader: UsageReader = read_go_usage,
        token_pass_usage_reader: UsageReader = read_token_pass_usage,
    ) -> None:
        self._session_factory = session_factory
        self._resolver = resolver
        self._credential_service = credential_service
        self._read_codex_usage = codex_usage_reader
        self._read_claude_usage = claude_usage_reader
        self._read_go_usage = go_usage_reader
        self._read_token_pass_usage = token_pass_usage_reader
        # Reads that recorded nothing (failed, or no running window), so such a
        # plan is not re-read on every listing. A recorded reading stamps the
        # credential itself, which a reconnect clears.
        self._unrecorded_at: dict[str, datetime] = {}

    async def refresh_stale(self, *, user_id: str) -> None:
        """Read each stale plan again; a failed read keeps the last reading."""
        async with self._session_factory() as session:
            records = (
                await session.scalars(
                    select(OrganizationCredential).where(
                        OrganizationCredential.scope == "user",
                        OrganizationCredential.owner_user_id == user_id,
                        OrganizationCredential.credential_kind == "oauth",
                        OrganizationCredential.deleted_at.is_(None),
                        OrganizationCredential.oauth_provider.in_(
                            [
                                SubscriptionOAuthProvider.OPENCODE_GO.value,
                                SubscriptionOAuthProvider.OPENAI_CODEX.value,
                                SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE.value,
                                SubscriptionOAuthProvider.VERCEL_TOKEN_PASS.value,
                            ]
                        ),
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
        now = datetime.now(tz=UTC)
        for credential_id in stale:
            self._unrecorded_at[credential_id] = now
        await asyncio.gather(
            *(self._read_logged(credential_id, user_id=user_id) for credential_id in stale)
        )

    async def _read_logged(self, credential_id: str, *, user_id: str) -> None:
        try:
            async with self._session_factory() as session:
                await self._read(session, credential_id, user_id=user_id)
        except Exception:  # noqa: BLE001 - a reading never fails the listing
            logger.warning(
                "subscription usage read failed",
                extra={"credential_id": credential_id},
                exc_info=True,
            )

    async def _read(
        self, session: AsyncSession, credential_id: str, *, user_id: str
    ) -> None:
        record = await session.get(OrganizationCredential, credential_id)
        if record is None:
            return
        reader = {
            SubscriptionOAuthProvider.OPENCODE_GO.value: self._read_go_usage,
            SubscriptionOAuthProvider.OPENAI_CODEX.value: self._read_codex_usage,
            SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE.value: self._read_claude_usage,
            SubscriptionOAuthProvider.VERCEL_TOKEN_PASS.value: self._read_token_pass_usage,
        }[record.oauth_provider]
        token, account_id = await self._resolver.subscription_access(session, record)
        # Keep a refreshed token, and hold no row lock over the provider call,
        # which bounds itself.
        await session.commit()
        usage = await reader(token, account_id)
        if usage is None:
            return
        account = dict(usage.account)
        if (
            record.oauth_provider == SubscriptionOAuthProvider.OPENAI_CODEX.value
            and account_id
        ):
            account.setdefault("workspace_id", account_id)
        del self._unrecorded_at[credential_id]
        await self._credential_service.record_user_oauth_usage(
            session,
            user_id=user_id,
            credential_id=credential_id,
            utilization=usage.utilization,
            resets_at=usage.resets_at,
            windows=usage.windows,
            account=account,
        )


def _observed_before(record: OrganizationCredential, read_before: datetime) -> bool:
    try:
        observed = datetime.fromisoformat(record.safe_metadata["usage_observed_at"])
    except (KeyError, ValueError):
        return True
    return observed < read_before
