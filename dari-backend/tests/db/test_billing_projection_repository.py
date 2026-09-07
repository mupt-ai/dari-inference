from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from agent_host.db import (
    OrganizationBillingState,
    apply_authoritative_balance_observation,
    claim_admission_repair,
    clamp_projected_spendable_balance,
    finalize_routing_billing_event,
    mark_routing_billing_event_ingested,
)
from billing_repository_test_support import (
    NOW,
    SessionFactory,
    as_utc,
    billing_event,
    seed_organization,
)
from billing_repository_test_support import (
    sqlite_sessions as sqlite_sessions,
)


@pytest.mark.asyncio
async def test_authoritative_observation_replaces_projection_up_or_down(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        organization_id = await seed_organization(
            session,
            "projection-observation",
            projected_balance=Decimal("20"),
        )
        lowered = await apply_authoritative_balance_observation(
            session,
            organization_id=organization_id,
            balance_usd=Decimal("12.5"),
            read_started_at=NOW,
        )
        raised = await apply_authoritative_balance_observation(
            session,
            organization_id=organization_id,
            balance_usd=Decimal("30"),
            read_started_at=NOW + timedelta(seconds=1),
        )
        await session.commit()

    assert lowered.accepted is True
    assert raised.accepted is True
    assert raised.state.projected_spendable_balance_usd == Decimal("30")
    assert as_utc(raised.state.metronome_balance_observed_at) == NOW + timedelta(
        seconds=1
    )


@pytest.mark.asyncio
async def test_observation_folds_in_charges_metronome_has_not_ingested(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        organization_id = await seed_organization(
            session,
            "projection-charge-fold",
            projected_balance=Decimal("10"),
        )
        # A Metronome read starts (NOW), then a charge finalizes locally before
        # the read is applied. Metronome cannot have ingested that charge.
        finalized = await finalize_routing_billing_event(
            session,
            billing_event(
                event_id="rbe_projection_fold",
                organization_id=organization_id,
                request_id="req_projection_fold",
                provider_cost="2.5000000000",
                router_fee="0.5000000000",
            ),
        )
        await session.commit()
        assert finalized.projection_charge_applied is True
        charge = Decimal(finalized.event.customer_charge_usd)

        stale_read = await apply_authoritative_balance_observation(
            session,
            organization_id=organization_id,
            balance_usd=Decimal("10"),
            read_started_at=NOW,
        )
        await session.commit()
        assert stale_read.accepted is True
        assert stale_read.state.projected_spendable_balance_usd == Decimal("10") - charge

        # Still not ingested by Metronome: a later read must keep subtracting it,
        # however old the charge is.
        later_read = await apply_authoritative_balance_observation(
            session,
            organization_id=organization_id,
            balance_usd=Decimal("10"),
            read_started_at=datetime.now(UTC) + timedelta(minutes=1),
        )
        await session.commit()
        assert later_read.accepted is True
        assert later_read.state.projected_spendable_balance_usd == Decimal("10") - charge

        # Once Metronome has ingested it before a read starts, that read's
        # balance already includes it.
        ingested_at = datetime.now(UTC) + timedelta(minutes=2)
        assert await mark_routing_billing_event_ingested(
            session,
            event_id=finalized.event.id,
            ingested_at=ingested_at,
        )
        await session.commit()
        fresh_read = await apply_authoritative_balance_observation(
            session,
            organization_id=organization_id,
            balance_usd=Decimal("10"),
            read_started_at=ingested_at + timedelta(seconds=1),
        )
        await session.commit()
        assert fresh_read.accepted is True
        assert fresh_read.state.projected_spendable_balance_usd == Decimal("10")


@pytest.mark.asyncio
async def test_observation_older_than_local_increment_is_rejected(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        organization_id = await seed_organization(
            session,
            "projection-increment-race",
            projected_balance=Decimal("20"),
        )
        state = await session.get(OrganizationBillingState, organization_id)
        assert state is not None
        state.last_local_increment_at = NOW
        await session.commit()

    async with sqlite_sessions() as session:
        result = await apply_authoritative_balance_observation(
            session,
            organization_id=organization_id,
            balance_usd=Decimal("0"),
            read_started_at=NOW,
        )
        await session.commit()

    assert result.accepted is False
    assert result.state.projected_spendable_balance_usd == Decimal("20")


@pytest.mark.asyncio
async def test_observation_must_be_newer_than_previous_observation(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        organization_id = await seed_organization(
            session,
            "projection-observation-order",
            projected_balance=Decimal("20"),
        )
        state = await session.get(OrganizationBillingState, organization_id)
        assert state is not None
        state.metronome_balance_observed_at = NOW
        await session.commit()

    async with sqlite_sessions() as session:
        result = await apply_authoritative_balance_observation(
            session,
            organization_id=organization_id,
            balance_usd=Decimal("50"),
            read_started_at=NOW - timedelta(seconds=1),
        )
        await session.commit()

    assert result.accepted is False
    assert result.state.projected_spendable_balance_usd == Decimal("20")


@pytest.mark.asyncio
async def test_negative_authoritative_balance_is_cached_as_zero(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        organization_id = await seed_organization(
            session,
            "projection-negative",
            projected_balance=Decimal("2"),
        )
        result = await apply_authoritative_balance_observation(
            session,
            organization_id=organization_id,
            balance_usd=Decimal("-1"),
            read_started_at=NOW,
        )
        await session.commit()

    assert result.accepted is True
    assert result.state.projected_spendable_balance_usd == Decimal("0")


@pytest.mark.asyncio
async def test_clamp_only_moves_projection_downward(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        organization_id = await seed_organization(
            session,
            "projection-clamp",
            projected_balance=Decimal("20"),
        )
        assert await clamp_projected_spendable_balance(
            session,
            organization_id=organization_id,
            ceiling_usd=Decimal("5"),
        )
        assert not await clamp_projected_spendable_balance(
            session,
            organization_id=organization_id,
            ceiling_usd=Decimal("10"),
        )
        await session.commit()

    assert (
        await _state(sqlite_sessions, organization_id)
    ).projected_spendable_balance_usd == Decimal("5")


@pytest.mark.asyncio
async def test_admission_repair_claim_is_rate_limited(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        organization_id = await seed_organization(session, "projection-repair-claim")
        assert await claim_admission_repair(session, organization_id=organization_id)
        assert not await claim_admission_repair(
            session, organization_id=organization_id
        )
        await session.commit()


async def _state(
    sessions: SessionFactory,
    organization_id: str,
) -> OrganizationBillingState:
    async with sessions() as session:
        state = await session.get(OrganizationBillingState, organization_id)
        assert state is not None
        return state
