from __future__ import annotations

from datetime import timedelta

import pytest

from agent_host.db import (
    MetronomeWebhookIdentityConflictError,
    MetronomeWebhookReceipt,
    claim_metronome_webhook_receipt,
)

from billing_repository_test_support import (
    NOW,
    SessionFactory,
    sqlite_sessions as sqlite_sessions,
)


@pytest.mark.asyncio
async def test_webhook_claim_rolls_back_with_side_effect_transaction(
    sqlite_sessions: SessionFactory,
) -> None:
    receipt = MetronomeWebhookReceipt(
        notification_id="notification-one",
        notification_type="payment_gate.payment_status",
        received_at=NOW,
        processed_at=NOW,
    )
    async with sqlite_sessions() as session:
        assert (await claim_metronome_webhook_receipt(session, receipt)).created
        await session.rollback()

    async with sqlite_sessions() as session:
        assert (
            await claim_metronome_webhook_receipt(
                session,
                MetronomeWebhookReceipt(
                    notification_id="notification-one",
                    notification_type="payment_gate.payment_status",
                    received_at=NOW + timedelta(minutes=1),
                    processed_at=NOW + timedelta(minutes=1),
                ),
            )
        ).created
        await session.commit()
        repeated = await claim_metronome_webhook_receipt(
            session,
            MetronomeWebhookReceipt(
                notification_id="notification-one",
                notification_type="payment_gate.payment_status",
                received_at=NOW + timedelta(minutes=2),
                processed_at=NOW + timedelta(minutes=2),
            ),
        )
        assert repeated.created is False
        with pytest.raises(
            MetronomeWebhookIdentityConflictError,
            match="resource identity",
        ):
            await claim_metronome_webhook_receipt(
                session,
                MetronomeWebhookReceipt(
                    notification_id="notification-one",
                    notification_type="commit.create",
                    received_at=NOW,
                    processed_at=NOW,
                ),
            )
        with pytest.raises(
            MetronomeWebhookIdentityConflictError,
            match="resource identity",
        ):
            await claim_metronome_webhook_receipt(
                session,
                MetronomeWebhookReceipt(
                    notification_id="notification-one",
                    notification_type="payment_gate.payment_status",
                    metronome_customer_id="customer_reused",
                    received_at=NOW,
                    processed_at=NOW,
                ),
            )
