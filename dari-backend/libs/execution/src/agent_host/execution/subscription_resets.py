"""List and spend a subscription's banked limit resets on the owner's request."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
import logging
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application import OrganizationCredentialService
from agent_host.contracts import SubscriptionOAuthProvider, SubscriptionUsage
from agent_host.db import OrganizationCredential

from .claude_recovery import ClaudeResetGrant, HttpClaudeResetClient
from .codex_recovery import HttpCodexUsageClient
from .organization_credentials import OrganizationCredentialResolver
from .subscription_reset import SubscriptionReset

logger = logging.getLogger(__name__)

# The last list of a subscription's resets, in its safe_metadata, shown when
# the provider refuses to list them again.
_SNAPSHOT_KEY = "resets_snapshot"
# How old a list may be and still stand in.
_SNAPSHOT_MAX_AGE = timedelta(hours=6)
# Answers that leave the reset in place, so the list stands.
_KEPT_ANSWERS = frozenset(
    {"cooldown", "nothing_to_reset", "not_limited", "ineligible", "no_credit"}
)


def _snapshot(
    record: OrganizationCredential,
) -> tuple[list[SubscriptionReset], datetime] | None:
    try:
        stored = json.loads(record.safe_metadata[_SNAPSHOT_KEY])
        read_at = datetime.fromisoformat(stored["read_at"])
        now = datetime.now(tz=UTC)
        if now - read_at > _SNAPSHOT_MAX_AGE:
            return None
        resets = [
            SubscriptionReset(
                id=item["id"],
                label=item["label"],
                expires_at=datetime.fromisoformat(item["expires_at"]) if item["expires_at"] else None,
                usable=item["usable"],
            )
            for item in stored["resets"]
        ]
    except (KeyError, TypeError, ValueError):
        return None
    # A reset that has expired since is gone.
    return [r for r in resets if r.expires_at is None or r.expires_at > now], read_at

# Names a ChatGPT credit's spend, so a repeat reuses its request id.
_USE_NAMESPACE = uuid.UUID("0c7d4b2e-8f1a-4c3e-9b6d-5a2e1f0d7c48")


class SubscriptionResets:
    def __init__(
        self,
        *,
        resolver: OrganizationCredentialResolver,
        credential_service: OrganizationCredentialService,
        codex_client: HttpCodexUsageClient,
        claude_client: HttpClaudeResetClient,
    ) -> None:
        self._resolver = resolver
        self._credential_service = credential_service
        self._codex = codex_client
        self._claude = claude_client

    async def list(
        self, session: AsyncSession, record: OrganizationCredential
    ) -> tuple[list[SubscriptionReset], datetime | None]:
        """The resets, and when they were read if the provider refused to
        list them now and the last list stands in; None when they are live.

        A list only shows: spending one always checks a fresh list first.
        """
        token, account_id = await self._access(session, record)
        try:
            if record.oauth_provider == SubscriptionOAuthProvider.OPENAI_CODEX.value:
                resets = await self._codex.resets(token, account_id)
            else:
                resets = await self._claude.resets(token)
        except Exception:
            snapshot = _snapshot(record)
            if snapshot is None:
                raise
            logger.info("serving the last banked resets", exc_info=True)
            return snapshot
        await self._store_snapshot(
            session,
            record.id,
            json.dumps(
                {
                    "read_at": datetime.now(tz=UTC).isoformat(),
                    "resets": [
                        {
                            "id": r.id,
                            "label": r.label,
                            "expires_at": r.expires_at.isoformat() if r.expires_at else None,
                            "usable": r.usable,
                        }
                        for r in resets
                    ],
                }
            ),
        )
        return resets, None

    async def use(
        self, session: AsyncSession, record: OrganizationCredential, reset_id: str
    ) -> str:
        """Spend one reset now; returns the provider's answer, "reset" on success.

        The reset is checked against a fresh list first: one already spent or
        gone answers "unavailable", and one not usable yet "not_usable".
        """
        token, account_id = await self._access(session, record)
        codex = record.oauth_provider == SubscriptionOAuthProvider.OPENAI_CODEX.value
        if not codex:
            # Never decide on a cached list.
            self._claude.forget(token)
        resets = await (self._codex.resets(token, account_id) if codex else self._claude.resets(token))
        reset = next((reset for reset in resets if reset.id == reset_id), None)
        if reset is None:
            return "unavailable"
        if not reset.usable:
            return "not_usable"
        if codex:
            result = await self._codex.consume_reset(
                token,
                account_id,
                # A credit is spent once, so a repeated request names the same spend.
                request_id=str(uuid.uuid5(_USE_NAMESPACE, f"{record.id}:{reset_id}")),
                credit_id=reset_id,
            )
        else:
            organization_uuid = await self._claude.organization_uuid(token)
            if organization_uuid is None:
                raise RuntimeError("Claude did not name the account's organization.")
            result = await self._claude.claim(
                token,
                ClaudeResetGrant(organization_uuid=organization_uuid, grant_id=reset_id),
                # One grant can hold several resets. The id names the grant and
                # how many of its resets were left when this use was chosen, so
                # a retry of the same use is the same request, and the next
                # reset of the grant is a new one.
                request_id=str(uuid.uuid5(_USE_NAMESPACE, f"{record.id}:{reset_id}:{reset.remaining}")),
            )
        if not codex:
            # Whatever the answer, the next read must come from Claude.
            self._claude.forget(token)
        if result not in _KEPT_ANSWERS:
            # The reset may be spent, so a list from before this spend is stale.
            await self._store_snapshot(session, record.id, None)
        if result == "reset":
            # The reset is spent either way; a failed usage read only leaves
            # the usage to be read later.
            try:
                usage = await (
                    self._codex.subscription_usage(token, account_id)
                    if codex
                    else self._claude.subscription_usage(token)
                )
            except Exception:  # noqa: BLE001
                logger.warning("usage read after a reset failed", exc_info=True)
                usage = None
            await self._readmit(session, record, usage)
        return result

    async def _store_snapshot(
        self, session: AsyncSession, credential_id: str, value: str | None
    ) -> None:
        """Set or clear the stored list, under the row lock, so no other write
        of the credential's metadata is overwritten."""
        loaded = await session.scalar(
            select(OrganizationCredential)
            .where(OrganizationCredential.id == credential_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if loaded is None:
            return
        metadata = dict(loaded.safe_metadata)
        if value is None:
            metadata.pop(_SNAPSHOT_KEY, None)
        else:
            metadata[_SNAPSHOT_KEY] = value
        if metadata != loaded.safe_metadata:
            loaded.safe_metadata = metadata
            await session.commit()
        else:
            await session.rollback()

    async def _access(
        self, session: AsyncSession, record: OrganizationCredential
    ) -> tuple[str, str | None]:
        token, account_id = await self._resolver.subscription_access(session, record)
        # Keep a refreshed token, and hold no row lock over the provider calls.
        await session.commit()
        return token, account_id

    async def _readmit(
        self,
        session: AsyncSession,
        record: OrganizationCredential,
        usage: SubscriptionUsage | None,
    ) -> None:
        record = await session.get(OrganizationCredential, record.id, populate_existing=True)
        if record is None:
            return
        record.unavailable_until = None
        record.unavailable_reason = None
        record.model_holds = {}
        await session.commit()
        if usage is not None and record.owner_user_id is not None:
            await self._credential_service.record_user_oauth_usage(
                session,
                user_id=record.owner_user_id,
                credential_id=record.id,
                utilization=usage.utilization,
                resets_at=usage.resets_at,
                windows=usage.windows,
                account=usage.account,
            )
