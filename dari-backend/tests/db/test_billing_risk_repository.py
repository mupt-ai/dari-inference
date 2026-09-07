from __future__ import annotations

from agent_host.db import (
    OrganizationBillingState,
    clear_organization_risk_block,
    set_organization_risk_block,
)
from agent_host.db.billing_state_repository import new_funding_is_blocked
from billing_repository_test_support import (
    SessionFactory,
    seed_organization,
)
from billing_repository_test_support import (
    sqlite_sessions as sqlite_sessions,
)


async def test_risk_block_stops_auto_reload_and_clearing_keeps_it_off(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        organization_id = await seed_organization(
            session,
            "risk_block",
            admission_ready=True,
            billing_active=True,
        )
        state = await session.get(OrganizationBillingState, organization_id)
        assert state is not None
        state.stripe_customer_id = "cus_risk_block"
        state.payment_method_desired_id = "pm_risk_block"
        state.payment_method_confirmed_id = "pm_risk_block"
        state.auto_reload_requested = True
        state.auto_reload_operational_status = "enabled"
        await session.flush()
        blocked = await set_organization_risk_block(
            session,
            organization_id=organization_id,
            reason="payment_dispute",
        )
        assert blocked.changed
        assert new_funding_is_blocked(blocked.state)
        assert blocked.state.auto_reload_operational_status == "failed"
        assert blocked.state.auto_reload_attention_reason == "payment_dispute"

        repeated = await set_organization_risk_block(
            session,
            organization_id=organization_id,
            reason="other",
        )
        assert not repeated.changed
        assert not repeated.accepted
        assert repeated.state.risk_block_reason == "payment_dispute"

        cleared = await clear_organization_risk_block(
            session,
            organization_id=organization_id,
        )
        assert cleared.changed
        assert cleared.state.risk_block_reason is None
        assert cleared.state.auto_reload_operational_status == "failed"
        assert not new_funding_is_blocked(cleared.state)
        assert not (
            await clear_organization_risk_block(
                session,
                organization_id=organization_id,
            )
        ).changed
