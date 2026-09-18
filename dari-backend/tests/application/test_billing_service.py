from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from agent_host.application import (
    BillingService,
    StripeSubscription,
    CreatedCheckoutSession,
)
from agent_host.application.billing import (
    _grant_credit_once,
    _upsert_billing_subscription,
)
from agent_host.db import (
    Organization,
    OrganizationBillingSubscription,
    OrganizationCreditGrant,
    User,
    metadata,
)


class _FakeStripeClient:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []
        self.event: dict[str, object] | None = None
        self.active_subscription: StripeSubscription | None = None

    def create_checkout_session(self, **kwargs: object) -> CreatedCheckoutSession:
        self.calls.append(kwargs)
        return CreatedCheckoutSession(
            id="cs_credit",
            url="https://checkout.example.test/credit",
        )

    def create_subscription_checkout_session(
        self,
        **kwargs: object,
    ) -> CreatedCheckoutSession:
        self.calls.append(kwargs)
        return CreatedCheckoutSession(
            id="cs_subscription",
            url="https://checkout.example.test/subscription",
        )

    def cancel_subscription(self, **kwargs: object) -> StripeSubscription:
        self.calls.append(kwargs)
        return StripeSubscription(
            id=str(kwargs["subscription_id"]),
            status="active",
            cancel_at_period_end=True,
            current_period_end=datetime(2026, 6, 1, tzinfo=UTC),
        )

    def resume_subscription(self, **kwargs: object) -> StripeSubscription:
        self.calls.append(kwargs)
        return StripeSubscription(
            id=str(kwargs["subscription_id"]),
            status="active",
            cancel_at_period_end=False,
            current_period_end=datetime(2026, 6, 1, tzinfo=UTC),
        )

    def find_active_subscription_for_organization(
        self,
        **kwargs: object,
    ) -> StripeSubscription | None:
        self.calls.append(kwargs)
        return self.active_subscription

    def apply_complimentary_coupon(self, **kwargs: object) -> StripeSubscription:
        self.calls.append(kwargs)
        return StripeSubscription(
            id=str(kwargs["subscription_id"]),
            status="active",
            cancel_at_period_end=False,
            current_period_end=datetime(2026, 6, 1, tzinfo=UTC),
            complimentary=True,
        )

    def create_complimentary_subscription(self, **kwargs: object) -> StripeSubscription:
        self.calls.append(kwargs)
        return StripeSubscription(
            id="sub_complimentary",
            status="active",
            cancel_at_period_end=False,
            current_period_end=datetime(2026, 6, 1, tzinfo=UTC),
            complimentary=True,
        )

    def revoke_complimentary_subscription(self, **kwargs: object) -> StripeSubscription:
        self.calls.append(kwargs)
        return StripeSubscription(
            id=str(kwargs["subscription_id"]),
            status="canceled",
            cancel_at_period_end=False,
            current_period_end=None,
        )

    def parse_webhook_event(self, *, payload: bytes, signature: str) -> dict:
        del payload
        assert signature == "test_signature"
        assert self.event is not None
        return self.event


async def _build_session_factory() -> tuple[
    AsyncEngine, async_sessionmaker[AsyncSession]
]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def _seed_org(session: AsyncSession, organization_id: str) -> None:
    now = datetime.now(tz=UTC)
    suffix = organization_id.removeprefix("org_")
    user = User(
        id=f"usr_{suffix}",
        supabase_user_id=f"sup_{suffix}",
        email=f"{suffix}@example.test",
        display_name=f"{suffix} owner",
        created_at=now,
    )
    session.add_all(
        [
            user,
            Organization(
                id=organization_id,
                name=f"{suffix} org",
                slug=f"{suffix}-org",
                created_by_user_id=user.id,
                created_at=now,
            ),
        ]
    )
    await session.commit()


def _billing(fake: _FakeStripeClient) -> BillingService:
    return BillingService(
        stripe_client=fake,
        web_app_url="https://app.example.test/",
        monthly_subscription_price_id="price_monthly",
    )


async def _dispatch(
    service: BillingService,
    fake: _FakeStripeClient,
    session: AsyncSession,
    event: dict[str, object],
) -> bool:
    fake.event = event
    return await service.handle_stripe_webhook(
        session,
        payload=b"{}",
        signature="test_signature",
    )


@pytest.mark.asyncio
async def test_subscription_checkout_cancel_and_resume_fallback_paths() -> None:
    fake = _FakeStripeClient()
    service = _billing(fake)
    engine, session_factory = await _build_session_factory()
    try:
        async with session_factory() as session:
            for organization_id in [
                "org_checkout",
                "org_cancel",
                "org_resume",
                "org_cancel_missing",
                "org_resume_not_canceling",
            ]:
                await _seed_org(session, organization_id)

            checkout = await service.create_checkout_session(
                organization_id="org_checkout",
                amount_usd=Decimal("12.50"),
            )
            subscription_checkout = await service.create_subscription_checkout_session(
                session,
                organization_id="org_checkout",
            )
            assert checkout.id == "cs_credit"
            assert subscription_checkout.id == "cs_subscription"
            assert fake.calls[0]["success_url"] == (
                "https://app.example.test/usage?checkout=success"
            )
            assert (
                fake.calls[2]["price_id"] == "price_monthly"
            )  # calls[1] is the guard lookup

            fake.active_subscription = StripeSubscription(
                id="sub_cancel_fallback",
                status="active",
                cancel_at_period_end=False,
                current_period_end=datetime(2026, 6, 1, tzinfo=UTC),
            )
            canceled = await service.cancel_subscription(
                session,
                organization_id="org_cancel",
            )
            assert canceled.id == "sub_cancel_fallback"
            assert canceled.cancel_at_period_end is True

            fake.active_subscription = StripeSubscription(
                id="sub_resume_fallback",
                status="active",
                cancel_at_period_end=True,
                current_period_end=datetime(2026, 6, 1, tzinfo=UTC),
            )
            resumed = await service.resume_subscription(
                session,
                organization_id="org_resume",
            )
            assert resumed.id == "sub_resume_fallback"
            assert resumed.cancel_at_period_end is False

            fake.active_subscription = None
            with pytest.raises(ValueError, match="active Pro plan"):
                await service.cancel_subscription(
                    session,
                    organization_id="org_cancel_missing",
                )

            fake.active_subscription = StripeSubscription(
                id="sub_not_canceling",
                status="active",
                cancel_at_period_end=False,
                current_period_end=datetime(2026, 6, 1, tzinfo=UTC),
            )
            with pytest.raises(ValueError, match="scheduled Pro cancellation"):
                await service.resume_subscription(
                    session,
                    organization_id="org_resume_not_canceling",
                )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_stripe_webhook_application_branches() -> None:
    fake = _FakeStripeClient()
    service = _billing(fake)
    engine, session_factory = await _build_session_factory()
    try:
        async with session_factory() as session:
            await _seed_org(session, "org_webhook")

            assert (
                await _dispatch(
                    service,
                    fake,
                    session,
                    {
                        "type": "checkout.session.completed",
                        "data": {"object": {"payment_status": "unpaid"}},
                    },
                )
                is False
            )
            with pytest.raises(ValueError, match="missing metadata"):
                await _dispatch(
                    service,
                    fake,
                    session,
                    {
                        "type": "checkout.session.completed",
                        "data": {
                            "object": {
                                "id": 123,
                                "payment_status": "paid",
                                "metadata": {},
                            }
                        },
                    },
                )
            with pytest.raises(ValueError, match="invalid metadata"):
                await _dispatch(
                    service,
                    fake,
                    session,
                    {
                        "type": "checkout.session.completed",
                        "data": {
                            "object": {
                                "id": "cs_invalid",
                                "payment_status": "paid",
                                "metadata": {"billing_kind": "credit_purchase"},
                            }
                        },
                    },
                )

            assert (
                await _dispatch(
                    service,
                    fake,
                    session,
                    {
                        "type": "checkout.session.completed",
                        "data": {
                            "object": {
                                "id": "cs_unknown_credit",
                                "payment_status": "paid",
                                "metadata": {
                                    "billing_kind": "credit_purchase",
                                    "organization_id": "org_missing",
                                    "credit_amount_usd": "25.00",
                                },
                            }
                        },
                    },
                )
                is False
            )
            credit_event = {
                "type": "checkout.session.completed",
                "data": {
                    "object": {
                        "id": "cs_known_credit",
                        "payment_status": "paid",
                        "metadata": {
                            "billing_kind": "credit_purchase",
                            "organization_id": "org_webhook",
                            "credit_amount_usd": "25.00",
                        },
                    }
                },
            }
            assert await _dispatch(service, fake, session, credit_event) is True
            assert await _dispatch(service, fake, session, credit_event) is False

            assert (
                await _dispatch(
                    service,
                    fake,
                    session,
                    {
                        "type": "checkout.session.completed",
                        "data": {
                            "object": {
                                "id": "cs_unknown_subscription",
                                "invoice": "in_unknown_subscription",
                                "subscription": "sub_unknown_subscription",
                                "payment_status": "paid",
                                "metadata": {
                                    "billing_kind": "monthly_subscription",
                                    "organization_id": "org_missing",
                                    "credit_amount_usd": "200.00",
                                },
                            }
                        },
                    },
                )
                is False
            )
            assert (
                await _dispatch(
                    service,
                    fake,
                    session,
                    {
                        "type": "checkout.session.completed",
                        "data": {
                            "object": {
                                "id": "cs_missing_invoice",
                                "subscription": "sub_missing_invoice",
                                "payment_status": "paid",
                                "metadata": {
                                    "billing_kind": "monthly_subscription",
                                    "organization_id": "org_webhook",
                                    "credit_amount_usd": "200.00",
                                },
                            }
                        },
                    },
                )
                is False
            )
            assert (
                await _dispatch(
                    service,
                    fake,
                    session,
                    {
                        "type": "checkout.session.completed",
                        "data": {
                            "object": {
                                "id": "cs_no_subscription",
                                "invoice": "in_no_subscription",
                                "payment_status": "paid",
                                "metadata": {
                                    "billing_kind": "monthly_subscription",
                                    "organization_id": "org_webhook",
                                    "credit_amount_usd": "200.00",
                                },
                            }
                        },
                    },
                )
                is True
            )

            with pytest.raises(ValueError, match="invalid subscription metadata"):
                await _dispatch(
                    service,
                    fake,
                    session,
                    {
                        "type": "invoice.paid",
                        "data": {
                            "object": {
                                "id": "in_invalid",
                                "metadata": {
                                    "billing_kind": "monthly_subscription",
                                },
                            }
                        },
                    },
                )
            assert (
                await _dispatch(
                    service,
                    fake,
                    session,
                    {
                        "type": "invoice.paid",
                        "data": {
                            "object": {
                                "id": "in_unknown_org",
                                "metadata": {
                                    "billing_kind": "monthly_subscription",
                                    "organization_id": "org_missing",
                                    "credit_amount_usd": "200.00",
                                },
                            }
                        },
                    },
                )
                is False
            )
            assert (
                await _dispatch(
                    service,
                    fake,
                    session,
                    {
                        "type": "invoice.paid",
                        "data": {
                            "object": {
                                "id": "in_known_org",
                                "metadata": {
                                    "billing_kind": "monthly_subscription",
                                    "organization_id": "org_webhook",
                                    "credit_amount_usd": "200.00",
                                },
                            }
                        },
                    },
                )
                is True
            )

            assert (
                await _dispatch(
                    service,
                    fake,
                    session,
                    {
                        "type": "customer.subscription.updated",
                        "data": {
                            "object": {
                                "id": "sub_unknown_org",
                                "status": "active",
                                "metadata": {
                                    "billing_kind": "monthly_subscription",
                                    "organization_id": "org_missing",
                                },
                            }
                        },
                    },
                )
                is False
            )
            assert (
                await _dispatch(
                    service,
                    fake,
                    session,
                    {
                        "type": "customer.subscription.deleted",
                        "data": {
                            "object": {
                                "id": "sub_deleted_webhook",
                                "status": "canceled",
                                "cancel_at_period_end": False,
                                "metadata": {
                                    "billing_kind": "monthly_subscription",
                                    "organization_id": "org_webhook",
                                },
                            }
                        },
                    },
                )
                is True
            )

            subscriptions = list(
                (
                    await session.scalars(
                        select(OrganizationBillingSubscription).where(
                            OrganizationBillingSubscription.organization_id
                            == "org_webhook"
                        )
                    )
                ).all()
            )
            grants = list(
                (
                    await session.scalars(
                        select(OrganizationCreditGrant).where(
                            OrganizationCreditGrant.organization_id == "org_webhook"
                        )
                    )
                ).all()
            )
            organization = await session.get(Organization, "org_webhook")
            assert len(subscriptions) >= 2
            assert {grant.source_id for grant in grants} >= {
                "cs_known_credit",
                "in_no_subscription",
                "in_known_org",
            }
            assert organization is not None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_billing_private_integrity_error_edges() -> None:
    class GrantIntegritySession:
        async def scalar(self, query: object) -> None:
            del query
            return None

        def add(self, item: object) -> None:
            del item

        async def commit(self) -> None:
            raise IntegrityError("", params={}, orig=Exception("different failure"))

    class UpsertMissingAfterRaceSession:
        def __init__(self) -> None:
            self.organization = SimpleNamespace(deleted_at=None)
            self.rolled_back = False

        async def scalar(self, query: object) -> None:
            del query
            return None

        def add(self, item: object) -> None:
            del item

        async def get(self, *args: object, **kwargs: object) -> SimpleNamespace:
            del args, kwargs
            return self.organization

        async def commit(self) -> None:
            raise IntegrityError("", params={}, orig=Exception("race"))

        async def rollback(self) -> None:
            self.rolled_back = True

    class UpsertDeletedAfterRaceSession(UpsertMissingAfterRaceSession):
        def __init__(self) -> None:
            super().__init__()
            self.scalar_calls = 0

        async def scalar(self, query: object) -> SimpleNamespace | None:
            del query
            self.scalar_calls += 1
            if self.scalar_calls == 1:
                return None
            return SimpleNamespace(deleted_at=datetime.now(tz=UTC))

    with pytest.raises(IntegrityError, match="different failure"):
        await _grant_credit_once(
            GrantIntegritySession(),  # type: ignore[arg-type]
            organization_id="org_webhook",
            amount_usd=Decimal("5.00"),
            grant_kind="purchase",
            source_type="stripe_checkout_session",
            source_id="cs_integrity",
            note="integrity",
        )

    missing_after_race = UpsertMissingAfterRaceSession()
    with pytest.raises(IntegrityError, match="race"):
        await _upsert_billing_subscription(
            missing_after_race,  # type: ignore[arg-type]
            organization_id="org_webhook",
            subscription_id="sub_race_missing",
            status="active",
            cancel_at_period_end=False,
            current_period_end=None,
            complimentary=False,
        )
    assert missing_after_race.rolled_back is True

    deleted_after_race = UpsertDeletedAfterRaceSession()
    await _upsert_billing_subscription(
        deleted_after_race,  # type: ignore[arg-type]
        organization_id="org_webhook",
        subscription_id="sub_race_deleted",
        status="active",
        cancel_at_period_end=False,
        current_period_end=None,
        complimentary=False,
    )
    assert deleted_after_race.rolled_back is True
