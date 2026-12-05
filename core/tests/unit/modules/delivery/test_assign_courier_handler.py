from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

from _fakes import (
    FakeCourierDirectory,
    FakeUnitOfWork,
    Storage,
    make_delivery,
)

from modules.delivery.application.commands import AssignCourier
from modules.delivery.application.handlers import AssignCourierHandler
from modules.delivery.application.ports import CourierInfo
from modules.delivery.domain.entities import Delivery
from modules.delivery.domain.value_objects import (
    AssignmentMode,
    CourierId,
    DeliveryStatus,
)

TENANT = "tenant-1"
COURIER_A = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
COURIER_B = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
NOW = datetime(2026, 1, 1, tzinfo=UTC)


def _seed(storage: Storage, *, tenant_id: str | None = TENANT) -> Delivery:
    delivery = make_delivery(tenant_id=tenant_id, for_order=uuid4())
    storage.deliveries[delivery.id.value] = delivery
    return delivery


def _seed_active_load(
    storage: Storage, *, courier_id: UUID, tenant_id: str | None = TENANT
) -> Delivery:
    delivery = make_delivery(tenant_id=tenant_id, for_order=uuid4())
    delivery.assign(
        courier_id=CourierId(courier_id),
        mode=AssignmentMode.AUTO,
        assigned_by=None,
        now=NOW,
    )
    delivery.pull_events()
    storage.deliveries[delivery.id.value] = delivery
    return delivery


def _command(
    delivery: Delivery,
    *,
    courier_id: UUID | None = None,
    actor_id: UUID | None = None,
) -> AssignCourier:
    return AssignCourier(
        delivery_id=delivery.id.value,
        courier_id=courier_id,
        actor_id=actor_id,
        message_id=uuid4(),
        correlation_id=uuid4(),
        tenant_id=TENANT,
    )


def _handler(
    storage: Storage, directory: FakeCourierDirectory
) -> AssignCourierHandler:
    return AssignCourierHandler(lambda: FakeUnitOfWork(storage), directory)


async def test_auto_assigns_least_loaded_courier_and_emits_event() -> None:
    storage = Storage()
    delivery = _seed(storage)
    _seed_active_load(storage, courier_id=COURIER_A)
    directory = FakeCourierDirectory(
        [CourierInfo(COURIER_A, TENANT), CourierInfo(COURIER_B, TENANT)]
    )
    handler = _handler(storage, directory)
    command = _command(delivery)

    await handler.handle(command)

    assert delivery.status is DeliveryStatus.ASSIGNED
    assert delivery.courier_id == CourierId(COURIER_B)
    assert delivery.assignment is not None
    assert delivery.assignment.mode is AssignmentMode.AUTO
    assert delivery.assignment.assigned_by is None
    assert delivery.version == 2
    assert storage.commits == 1
    assert len(storage.messages) == 1

    message = storage.messages[0]
    assert message.event_type == "delivery.events.delivery-assigned"
    assert message.topic == "delivery.events.delivery-assigned.v1"
    assert message.aggregate_id == str(delivery.id.value)
    assert message.payload["causation_id"] == str(command.message_id)
    assert message.payload["payload"]["courierId"] == str(COURIER_B)


async def test_manual_assigns_requested_courier_with_actor() -> None:
    storage = Storage()
    delivery = _seed(storage)
    actor = uuid4()
    directory = FakeCourierDirectory([CourierInfo(COURIER_A, TENANT)])
    handler = _handler(storage, directory)

    await handler.handle(_command(delivery, courier_id=COURIER_A, actor_id=actor))

    assert delivery.status is DeliveryStatus.ASSIGNED
    assert delivery.courier_id == CourierId(COURIER_A)
    assert delivery.assignment is not None
    assert delivery.assignment.mode is AssignmentMode.MANUAL
    assert delivery.assignment.assigned_by == actor
    assert storage.commits == 1
    assert len(storage.messages) == 1


async def test_no_active_couriers_leaves_delivery_pending() -> None:
    storage = Storage()
    delivery = _seed(storage)
    handler = _handler(storage, FakeCourierDirectory())

    await handler.handle(_command(delivery))

    assert delivery.status is DeliveryStatus.PENDING_ASSIGNMENT
    assert delivery.version == 1
    assert storage.commits == 0
    assert storage.messages == []


async def test_manual_inactive_courier_leaves_delivery_pending() -> None:
    storage = Storage()
    delivery = _seed(storage)
    handler = _handler(storage, FakeCourierDirectory())

    await handler.handle(_command(delivery, courier_id=COURIER_A))

    assert delivery.status is DeliveryStatus.PENDING_ASSIGNMENT
    assert storage.commits == 0
    assert storage.messages == []


async def test_already_assigned_is_a_noop() -> None:
    storage = Storage()
    delivery = _seed(storage)
    delivery.assign(
        courier_id=CourierId(COURIER_A),
        mode=AssignmentMode.AUTO,
        assigned_by=None,
        now=NOW,
    )
    delivery.pull_events()
    handler = _handler(
        storage, FakeCourierDirectory([CourierInfo(COURIER_B, TENANT)])
    )

    await handler.handle(_command(delivery))

    assert delivery.courier_id == CourierId(COURIER_A)
    assert delivery.version == 2
    assert storage.commits == 0
    assert storage.messages == []


async def test_unknown_delivery_is_ignored() -> None:
    storage = Storage()
    handler = _handler(
        storage, FakeCourierDirectory([CourierInfo(COURIER_A, TENANT)])
    )
    command = AssignCourier(
        delivery_id=uuid4(),
        message_id=uuid4(),
        correlation_id=uuid4(),
        tenant_id=TENANT,
    )

    await handler.handle(command)

    assert storage.commits == 0
    assert storage.messages == []
