from __future__ import annotations


import pytest

from agent_host.db import (
    BillingRecordConflictError,
    record_stripe_customer_once,
)

from billing_repository_test_support import (
    SessionFactory,
    seed_organization,
    sqlite_sessions as sqlite_sessions,
)


@pytest.mark.asyncio
async def test_stripe_customer_identity_is_attach_once(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        organization_id = await seed_organization(session, "stripe_identity")
        attached = await record_stripe_customer_once(
            session,
            organization_id=organization_id,
            stripe_customer_id="cus_identity",
        )
        assert attached.changed is True
        repeated = await record_stripe_customer_once(
            session,
            organization_id=organization_id,
            stripe_customer_id="cus_identity",
        )
        assert repeated.changed is False
        with pytest.raises(BillingRecordConflictError, match="cannot be replaced"):
            await record_stripe_customer_once(
                session,
                organization_id=organization_id,
                stripe_customer_id="cus_other",
            )

        other_id = await seed_organization(session, "stripe_identity_other")
        with pytest.raises(BillingRecordConflictError, match="another organization"):
            await record_stripe_customer_once(
                session,
                organization_id=other_id,
                stripe_customer_id="cus_identity",
            )
