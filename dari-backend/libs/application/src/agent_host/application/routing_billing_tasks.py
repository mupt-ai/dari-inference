"""Durable task handoff around canonical routing-billing finalization."""

from __future__ import annotations

from dataclasses import dataclass
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import RoutingBillingFinalizationPayload
from agent_host.db import (
    RoutingBillingEvent,
    record_routing_billing_delivery_task,
)

from .cloud_tasks import CloudTaskQueue, CloudTasksGateway
from .routing_billing import (
    BillingEventFinalizationResult,
    RoutingBillingService,
)


@dataclass(frozen=True, slots=True)
class DeliveryTaskHandoff:
    event_id: str
    task_name: str | None
    created: bool


class RoutingBillingTaskCoordinator:
    """Commit canonical state first, then hand pending delivery to Cloud Tasks."""

    def __init__(
        self,
        *,
        billing: RoutingBillingService,
        cloud_tasks: CloudTasksGateway | None,
        delivery_queue: CloudTaskQueue | None,
    ) -> None:
        self._billing = billing
        self._cloud_tasks = cloud_tasks
        self._delivery_queue = delivery_queue

    async def finalize(
        self,
        session: AsyncSession,
        payload: RoutingBillingFinalizationPayload,
    ) -> BillingEventFinalizationResult:
        """Finalize once and require a durable task handoff for billable events."""
        result = await self._billing.finalize(session, payload)
        event = result.event
        if event is not None and event.delivery_status == "pending":
            await self.ensure_delivery_task(session, event_id=event.id)
        return result

    async def ensure_delivery_task(
        self,
        session: AsyncSession,
        *,
        event_id: str,
    ) -> DeliveryTaskHandoff:
        """Idempotently create the initial task for a pending event."""
        self._require_task_configuration()
        event = await session.scalar(
            select(RoutingBillingEvent).where(RoutingBillingEvent.id == event_id)
        )
        if event is None:
            raise ValueError("Routing billing event does not exist.")
        if event.delivery_status != "pending":
            return DeliveryTaskHandoff(event_id=event_id, task_name=None, created=False)
        if event.delivery_task_name is not None:
            return DeliveryTaskHandoff(
                event_id=event_id,
                task_name=event.delivery_task_name,
                created=False,
            )
        return await self._create_and_record_delivery_task(
            session,
            event_id=event_id,
            task_id=f"metronome-{event_id}",
            expected_task_name=None,
        )

    async def reenqueue_stale_delivery_task(
        self,
        session: AsyncSession,
        *,
        event_id: str,
        expected_task_name: str | None,
    ) -> DeliveryTaskHandoff:
        """Enqueue a fresh retry for a stale pending event."""
        return await self._create_and_record_delivery_task(
            session,
            event_id=event_id,
            task_id=f"metronome-{event_id}-{uuid.uuid4().hex}",
            expected_task_name=expected_task_name,
        )

    async def _create_and_record_delivery_task(
        self,
        session: AsyncSession,
        *,
        event_id: str,
        task_id: str,
        expected_task_name: str | None,
    ) -> DeliveryTaskHandoff:
        cloud_tasks, delivery_queue = self._require_task_configuration()
        created = await cloud_tasks.create_json_task(
            queue=delivery_queue,
            task_id=task_id,
            payload={"event_id": event_id},
        )
        recorded = await record_routing_billing_delivery_task(
            session,
            event_id=event_id,
            task_name=created.task_name,
            expected_task_name=expected_task_name,
        )
        await session.commit()
        return DeliveryTaskHandoff(
            event_id=event_id,
            task_name=created.task_name,
            created=recorded,
        )

    def _require_task_configuration(
        self,
    ) -> tuple[CloudTasksGateway, CloudTaskQueue]:
        if self._cloud_tasks is None or self._delivery_queue is None:
            raise RuntimeError("Cloud Tasks billing handoff is not configured.")
        return self._cloud_tasks, self._delivery_queue
