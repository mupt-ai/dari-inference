"""Metronome webhook notification claim persistence."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from .billing_models import MetronomeWebhookReceipt
from .billing_repository_support import (
    BillingRecordConflictError,
    IdempotentRecordResult,
    insert_do_nothing,
    require_aware_datetime,
    require_transient,
)


class MetronomeWebhookIdentityConflictError(BillingRecordConflictError):
    """A Metronome notification ID was reused for another signed identity."""


async def claim_metronome_webhook_receipt(
    session: AsyncSession,
    proposed: MetronomeWebhookReceipt,
) -> IdempotentRecordResult[MetronomeWebhookReceipt]:
    """Claim a notification inside the transaction applying its side effect."""
    require_transient(proposed)
    require_aware_datetime(proposed.received_at, field="received_at")
    require_aware_datetime(proposed.processed_at, field="processed_at")
    created = await insert_do_nothing(session, proposed)
    winner = await session.get(
        MetronomeWebhookReceipt,
        proposed.notification_id,
        populate_existing=True,
    )
    if winner is None:
        raise BillingRecordConflictError("Metronome notification claim failed.")
    if (
        winner.notification_type,
        winner.metronome_customer_id,
        winner.metronome_contract_id,
    ) != (
        proposed.notification_type,
        proposed.metronome_customer_id,
        proposed.metronome_contract_id,
    ):
        raise MetronomeWebhookIdentityConflictError(
            "Metronome notification ID was reused for another resource identity."
        )
    return IdempotentRecordResult(record=winner, created=created)
