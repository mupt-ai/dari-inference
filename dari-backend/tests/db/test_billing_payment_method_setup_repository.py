"""Minimal payment-method setup repository behavior."""

from __future__ import annotations

from agent_host.db import (
    OrganizationBillingState,
    claim_payment_method_setup_card,
    confirm_payment_method_setup_card,
    record_payment_method_setup_session,
)

from billing_repository_test_support import (
    SessionFactory,
    seed_organization,
    sqlite_sessions as sqlite_sessions,  # noqa: F401
)


async def _ready_org(sessions: SessionFactory, suffix: str) -> str:
    async with sessions() as session:
        organization_id = await seed_organization(
            session,
            suffix,
            with_billing_state=False,
        )
        session.add(
            OrganizationBillingState(
                organization_id=organization_id,
                stripe_customer_id=f"cus_{suffix}",
            )
        )
        await session.commit()
        return organization_id


async def test_card_command_is_retriable_and_completion_is_idempotent(
    sqlite_sessions: SessionFactory,
) -> None:
    organization_id = await _ready_org(sqlite_sessions, "setup")
    async with sqlite_sessions() as session:
        await record_payment_method_setup_session(
            session,
            organization_id=organization_id,
            stripe_customer_id="cus_setup",
            checkout_session_id="cs_setup",
        )
        assert (
            await claim_payment_method_setup_card(
                session,
                organization_id=organization_id,
                stripe_customer_id="cus_setup",
                checkout_session_id="cs_setup",
                payment_method_id="pm_setup",
            )
            == "apply"
        )
        assert await confirm_payment_method_setup_card(
            session,
            organization_id=organization_id,
            checkout_session_id="cs_setup",
            payment_method_id="pm_setup",
        )
        assert (
            await claim_payment_method_setup_card(
                session,
                organization_id=organization_id,
                stripe_customer_id="cus_setup",
                checkout_session_id="cs_setup",
                payment_method_id="pm_setup",
            )
            == "completed"
        )
        assert not await confirm_payment_method_setup_card(
            session,
            organization_id=organization_id,
            checkout_session_id="cs_setup",
            payment_method_id="pm_setup",
        )
        await session.commit()


async def test_only_current_checkout_can_claim_the_card_command(
    sqlite_sessions: SessionFactory,
) -> None:
    organization_id = await _ready_org(sqlite_sessions, "superseded")
    async with sqlite_sessions() as session:
        await record_payment_method_setup_session(
            session,
            organization_id=organization_id,
            stripe_customer_id="cus_superseded",
            checkout_session_id="cs_old",
        )
        await record_payment_method_setup_session(
            session,
            organization_id=organization_id,
            stripe_customer_id="cus_superseded",
            checkout_session_id="cs_new",
        )
        assert (
            await claim_payment_method_setup_card(
                session,
                organization_id=organization_id,
                stripe_customer_id="cus_superseded",
                checkout_session_id="cs_old",
                payment_method_id="pm_old",
            )
            == "superseded"
        )
