"""Lifecycle tests for ``DeliveryAssignmentSweeper`` (no Kafka, no DB).

The sweeper only needs a fake ``AssignCourierHandler`` and a fake pending
list; ``run_once``/``start``/``stop`` are exercised directly.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import cast
from uuid import UUID, uuid4

from _fakes import make_delivery

from modules.delivery.application.commands import AssignCourier
from modules.delivery.application.handlers import AssignCourierHandler
from modules.delivery.domain.entities import Delivery
from modules.delivery.infrastructure.assignment_sweeper import (
    DeliveryAssignmentSweeper,
)

TENANT = "tenant-1"

PendingLister = Callable[[int], Awaitable[list[Delivery]]]


class _RecordingAssignHandler:
    """Fake ``AssignCourierHandler``: records commands, optionally fails."""

    def __init__(self, fail_for: frozenset[UUID] = frozenset()) -> None:
        self.calls: list[AssignCourier] = []
        self.fail_for = fail_for

    async def handle(self, command: AssignCourier) -> None:
        self.calls.append(command)
        if command.delivery_id in self.fail_for:
            raise RuntimeError(f"assignment failed for {command.delivery_id}")


def _as_handler(fake: _RecordingAssignHandler) -> AssignCourierHandler:
    # The sweeper only calls ``handle``; a cast keeps mypy quiet without
    # duplicating the real handler's constructor.
    return cast(AssignCourierHandler, fake)


def _deliveries(count: int) -> list[Delivery]:
    return [
        make_delivery(tenant_id=TENANT, for_order=uuid4()) for _ in range(count)
    ]


def _lister(
    deliveries: list[Delivery], seen_limits: list[int] | None = None
) -> PendingLister:
    async def list_pending(limit: int) -> list[Delivery]:
        if seen_limits is not None:
            seen_limits.append(limit)
        return deliveries[:limit]

    return list_pending


async def test_run_once_returns_count_and_assigns_each_delivery() -> None:
    deliveries = _deliveries(3)
    seen_limits: list[int] = []
    fake = _RecordingAssignHandler()
    sweeper = DeliveryAssignmentSweeper(
        _as_handler(fake),
        _lister(deliveries, seen_limits),
        interval_s=0.01,
        batch_size=7,
    )

    processed = await sweeper.run_once()

    assert processed == 3
    assert seen_limits == [7]
    assert [call.delivery_id for call in fake.calls] == [
        delivery.id.value for delivery in deliveries
    ]
    assert all(call.tenant_id == TENANT for call in fake.calls)
    # Each sweep pass uses fresh message/correlation ids.
    assert len({call.message_id for call in fake.calls}) == 3
    assert len({call.correlation_id for call in fake.calls}) == 3


async def test_run_once_handles_empty_batch() -> None:
    fake = _RecordingAssignHandler()
    sweeper = DeliveryAssignmentSweeper(
        _as_handler(fake), _lister([]), interval_s=0.01, batch_size=10
    )

    assert await sweeper.run_once() == 0
    assert fake.calls == []


async def test_run_once_continues_after_handler_failure() -> None:
    """A failing assignment must not abort the rest of the sweep (T-A.4)."""
    deliveries = _deliveries(3)
    fake = _RecordingAssignHandler(
        fail_for=frozenset({deliveries[0].id.value, deliveries[2].id.value})
    )
    sweeper = DeliveryAssignmentSweeper(
        _as_handler(fake), _lister(deliveries), interval_s=0.01, batch_size=10
    )

    processed = await sweeper.run_once()

    # All three were attempted; the return value counts listed deliveries
    # (including the failed ones) — documented behaviour of ``run_once``.
    assert processed == 3
    assert [call.delivery_id for call in fake.calls] == [
        delivery.id.value for delivery in deliveries
    ]


async def test_start_then_stop_terminates_the_task() -> None:
    deliveries = _deliveries(2)
    fake = _RecordingAssignHandler()
    sweeper = DeliveryAssignmentSweeper(
        _as_handler(fake), _lister(deliveries), interval_s=0.01, batch_size=10
    )
    stop_event = asyncio.Event()

    task = sweeper.start(stop_event)
    await asyncio.sleep(0.05)
    assert not task.done(), "sweeper must keep running until stop()"
    assert fake.calls, "at least one sweep pass must have run"

    # Must not hang: bounded by wait_for.
    await asyncio.wait_for(sweeper.stop(), timeout=5.0)

    assert task.done()
    assert task.cancelled()


async def test_stop_without_start_returns_immediately() -> None:
    fake = _RecordingAssignHandler()
    sweeper = DeliveryAssignmentSweeper(
        _as_handler(fake), _lister([]), interval_s=0.01, batch_size=10
    )

    await asyncio.wait_for(sweeper.stop(), timeout=1.0)

    assert fake.calls == []


async def test_run_exits_immediately_when_stop_event_is_set() -> None:
    fake = _RecordingAssignHandler()
    sweeper = DeliveryAssignmentSweeper(
        _as_handler(fake), _lister(_deliveries(1)), interval_s=0.01, batch_size=10
    )
    stop_event = asyncio.Event()
    stop_event.set()

    await asyncio.wait_for(sweeper.run(stop_event), timeout=1.0)

    assert fake.calls == []
