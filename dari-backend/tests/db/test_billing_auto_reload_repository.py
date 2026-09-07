from __future__ import annotations

from agent_host.db import (
    OrganizationBillingState,
    apply_authoritative_auto_reload_outcome,
    disable_organization_auto_reload,
    request_organization_auto_reload,
    set_organization_risk_block,
)

from billing_repository_test_support import (
    SessionFactory,
    seed_organization,
    sqlite_sessions as sqlite_sessions,  # noqa: F401
)


async def test_intent_and_provider_outcome_are_small_and_serialized(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        organization_id = await seed_organization(session, "reload_lean")
        state = await session.get(OrganizationBillingState, organization_id)
        assert state is not None
        state.stripe_customer_id = "cus_reload_lean"
        await session.commit()

    async with sqlite_sessions() as session:
        await request_organization_auto_reload(
            session,
            organization_id=organization_id,
        )
        await apply_authoritative_auto_reload_outcome(
            session,
            organization_id=organization_id,
            operational_status="enabled",
        )
        await session.commit()

    async with sqlite_sessions() as session:
        state = await session.get(OrganizationBillingState, organization_id)
        assert state is not None
        assert state.auto_reload_requested is True
        assert state.auto_reload_operational_status == "enabled"
        await disable_organization_auto_reload(
            session,
            organization_id=organization_id,
        )
        await apply_authoritative_auto_reload_outcome(
            session,
            organization_id=organization_id,
            expected_requested=False,
            operational_status="disabled",
        )
        await session.commit()
        assert state.auto_reload_requested is False
        assert state.auto_reload_operational_status == "disabled"


async def test_risk_block_clamps_provider_status(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        organization_id = await seed_organization(session, "reload_block")
        state = await session.get(OrganizationBillingState, organization_id)
        assert state is not None
        state.stripe_customer_id = "cus_reload_block"
        await request_organization_auto_reload(
            session,
            organization_id=organization_id,
        )
        await set_organization_risk_block(
            session,
            organization_id=organization_id,
            reason="payment_dispute",
        )
        outcome = await apply_authoritative_auto_reload_outcome(
            session,
            organization_id=organization_id,
            operational_status="enabled",
        )
        await session.commit()

        assert outcome.state.auto_reload_operational_status == "failed"
        assert outcome.state.auto_reload_attention_reason == "billing_hold"
