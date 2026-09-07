from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from agent_host.application.cloud_tasks import CloudTaskCreation, CloudTaskQueue
from agent_host.application.routing_billing_tasks import RoutingBillingTaskCoordinator
from agent_host.db import BillingEventFinalizationResult, RoutingBillingEvent
from billing_repository_test_support import (
    SessionFactory,
    billing_event,
    seed_organization,
)
from billing_repository_test_support import (
    sqlite_sessions as sqlite_sessions,
)
from sqlalchemy.ext.asyncio import AsyncSession

NOW = datetime(2026, 8, 31, 20, tzinfo=UTC)


class _Billing:
    def __init__(self, result: BillingEventFinalizationResult) -> None:
        self.result = result
        self.calls = 0

    async def finalize(
        self,
        _session: AsyncSession,
        _payload: object,
    ) -> BillingEventFinalizationResult:
        self.calls += 1
        return self.result


class _CloudTasks:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, object]]] = []

    async def create_json_task(
        self,
        *,
        queue: CloudTaskQueue,
        task_id: str,
        payload: dict[str, object],
    ) -> CloudTaskCreation:
        self.calls.append((task_id, payload))
        return CloudTaskCreation(
            task_name=queue.task_name(task_id),
            already_existed=False,
        )


def _event(*, organization_id: str, event_id: str = "rbe_test") -> RoutingBillingEvent:
    event = billing_event(
        event_id=event_id,
        organization_id=organization_id,
        request_id=f"req_{event_id}",
        provider_cost="0.0200000000",
        router_fee="0.0010000000",
    )
    return event


def _queue() -> CloudTaskQueue:
    return CloudTaskQueue(
        project_id="dari-test",
        location="us-central1",
        queue_id="dari-metronome-deliver-test",
    )


@pytest.mark.asyncio
async def test_finalize_commits_then_enqueues_and_records_named_delivery_task(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as setup:
        organization_id = await seed_organization(setup, "task_finalize")
        event = _event(organization_id=organization_id)
        setup.add(event)
        await setup.commit()

    billing = _Billing(
        BillingEventFinalizationResult(
            event=event,
            created=True,
            projection_charge_applied=False,
            lease_released=False,
        )
    )
    tasks = _CloudTasks()
    coordinator = RoutingBillingTaskCoordinator(
        billing=billing,  # type: ignore[arg-type]
        cloud_tasks=tasks,  # type: ignore[arg-type]
        delivery_queue=_queue(),
    )
    async with sqlite_sessions() as session:
        await coordinator.finalize(session, SimpleNamespace())  # type: ignore[arg-type]

    assert billing.calls == 1
    assert tasks.calls == [("metronome-rbe_test", {"event_id": "rbe_test"})]
    async with sqlite_sessions() as verify:
        persisted = await verify.get(RoutingBillingEvent, "rbe_test")
        assert persisted is not None
        assert persisted.delivery_task_name == _queue().task_name("metronome-rbe_test")
        assert persisted.task_enqueued_at is not None


@pytest.mark.asyncio
async def test_stale_task_reenqueue_records_a_fresh_identity(
    sqlite_sessions: SessionFactory,
) -> None:
    old_task = _queue().task_name("metronome-rbe_replace-g7")
    async with sqlite_sessions() as setup:
        organization_id = await seed_organization(setup, "task_replace")
        event = _event(
            organization_id=organization_id,
            event_id="rbe_replace",
        )
        event.delivery_task_name = old_task
        event.task_enqueued_at = NOW
        setup.add(event)
        await setup.commit()

    tasks = _CloudTasks()
    coordinator = RoutingBillingTaskCoordinator(
        billing=_Billing(  # type: ignore[arg-type]
            BillingEventFinalizationResult(
                event=None,
                created=False,
                projection_charge_applied=False,
                lease_released=False,
            )
        ),
        cloud_tasks=tasks,  # type: ignore[arg-type]
        delivery_queue=_queue(),
    )
    async with sqlite_sessions() as session:
        result = await coordinator.reenqueue_stale_delivery_task(
            session,
            event_id="rbe_replace",
            expected_task_name=old_task,
        )
    assert result.task_name is not None
    assert result.task_name != old_task
    assert tasks.calls[0][0].startswith("metronome-rbe_replace-")
    assert tasks.calls[0][1] == {"event_id": "rbe_replace"}
