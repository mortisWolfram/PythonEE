from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from uuid import uuid4

import structlog

from modules.delivery.application.commands import AssignCourier
from modules.delivery.application.handlers import AssignCourierHandler
from modules.delivery.domain.entities import Delivery

log = structlog.get_logger(__name__)

PendingLister = Callable[[int], Awaitable[list[Delivery]]]


class DeliveryAssignmentSweeper:
    """Periodic retry for deliveries stuck in ``pending_assignment``.

    Used when no courier was available at creation time (ADR-0008 §3).
    Wired into ``Container``: started in ``start()`` and stopped in ``stop()``.
    """

    def __init__(
        self,
        assign_handler: AssignCourierHandler,
        list_pending: PendingLister,
        interval_s: float = 30.0,
        batch_size: int = 100,
    ) -> None:
        self._assign_handler = assign_handler
        self._list_pending = list_pending
        self._interval_s = interval_s
        self._batch_size = batch_size
        self._task: asyncio.Task[None] | None = None

    async def run_once(self) -> int:
        """Try to assign every pending delivery of the current batch.

        Returns the number of deliveries the handler was invoked for. A
        failure for one delivery is logged and does not stop the sweep.
        """
        deliveries = await self._list_pending(self._batch_size)
        for delivery in deliveries:
            try:
                await self._assign_handler.handle(
                    AssignCourier(
                        delivery_id=delivery.id.value,
                        message_id=uuid4(),
                        correlation_id=uuid4(),
                        tenant_id=delivery.tenant_id,
                    )
                )
            except Exception:
                log.exception(
                    "delivery_assignment_sweep_failed",
                    delivery_id=str(delivery.id.value),
                )
        return len(deliveries)

    async def run(self, stop_event: asyncio.Event) -> None:
        """Sweep until ``stop_event`` is set."""
        while not stop_event.is_set():
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("delivery_assignment_sweep_iteration_failed")
            try:
                await asyncio.wait_for(
                    stop_event.wait(), timeout=self._interval_s
                )
            except TimeoutError:
                continue
            except asyncio.CancelledError:
                raise

    def start(self, stop_event: asyncio.Event) -> asyncio.Task[None]:
        self._task = asyncio.create_task(
            self.run(stop_event), name="delivery-assignment-sweeper"
        )
        return self._task

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        await asyncio.gather(self._task, return_exceptions=True)
        self._task = None
