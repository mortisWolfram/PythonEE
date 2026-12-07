from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from _fakes import FakeUnitOfWork, Storage, make_delivery

from modules.delivery.application.commands import MarkDelivered
from modules.delivery.application.handlers import MarkDeliveredHandler
from modules.delivery.domain.entities import Delivery
from modules.delivery.domain.exceptions import (
    AccessDeniedError,
    DeliveryNotFoundError,
)
from modules.delivery.domain.value_objects import CourierId, DeliveryStatus

TENANT = "tenant-1"
COURIER = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
OTHER = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
NOW = datetime(2026, 1, 1, tzinfo=UTC)


def _seed_assigned(
    storage: Storage,
    *,
    courier_id: UUID = COURIER,
    picked_up: bool = False,
    tenant_id: str | None = TENANT,
) -> Delivery:
    delivery = make_delivery(tenant_id=tenant_id, for_order=uuid4())
    delivery.assign(
        courier_id=CourierId(courier_id),
        mode="auto",
        assigned_by=None,
        now=NOW,
    )
    if picked_up:
        delivery.pick_up(NOW + timedelta(minutes=1))
    delivery.pull_events()
    storage.deliveries[delivery.id.value] = delivery
    return delivery


def _command(
    delivery: Delivery,
    *,
    courier_id: UUID = COURIER,
) -> MarkDelivered:
    return MarkDelivered(
        delivery_id=delivery.id.value,
        courier_id=courier_id,
        message_id=uuid4(),
        correlation_id=uuid4(),
        tenant_id=TENANT,
    )


def _handler(storage: Storage) -> MarkDeliveredHandler:
    return MarkDeliveredHandler(lambda: FakeUnitOfWork(storage))


async def test_marks_assigned_delivery_delivered_and_emits_event() -> None:
    storage = Storage()
    delivery = _seed_assigned(storage)
    command = _command(delivery)

    await _handler(storage).handle(command)

    assert delivery.status is DeliveryStatus.DELIVERED
    assert delivery.delivered_at is not None
    assert delivery.version == 3
    assert storage.commits == 1
    assert len(storage.messages) == 1

    message = storage.messages[0]
    assert message.event_type == "delivery.events.delivery-completed"
    assert message.topic == "delivery.events.delivery-completed.v1"
    assert message.payload["causation_id"] == str(command.message_id)
    payload = message.payload["payload"]
    assert payload["deliveryId"] == str(delivery.id.value)
    assert payload["orderId"] == str(delivery.order_id.value)
    assert payload["courierId"] == str(COURIER)


async def test_marks_picked_up_delivery_delivered() -> None:
    storage = Storage()
    delivery = _seed_assigned(storage, picked_up=True)

    await _handler(storage).handle(_command(delivery))

    assert delivery.status is DeliveryStatus.DELIVERED
    assert storage.commits == 1


async def test_foreign_courier_is_denied() -> None:
    storage = Storage()
    delivery = _seed_assigned(storage)

    with pytest.raises(AccessDeniedError):
        await _handler(storage).handle(_command(delivery, courier_id=OTHER))

    assert delivery.status is DeliveryStatus.ASSIGNED
    assert storage.commits == 0
    assert storage.messages == []


async def test_already_delivered_is_a_noop() -> None:
    storage = Storage()
    delivery = _seed_assigned(storage)
    await _handler(storage).handle(_command(delivery))
    storage.messages.clear()
    storage.commits = 0

    await _handler(storage).handle(_command(delivery))

    assert delivery.version == 3
    assert storage.commits == 0
    assert storage.messages == []


async def test_pending_delivery_has_no_owner_and_is_denied() -> None:
    storage = Storage()
    delivery = make_delivery(for_order=uuid4())
    storage.deliveries[delivery.id.value] = delivery

    # A pending delivery has no courier, so ownership is checked first.
    with pytest.raises(AccessDeniedError):
        await _handler(storage).handle(_command(delivery))

    assert delivery.status is DeliveryStatus.PENDING_ASSIGNMENT
    assert storage.commits == 0


async def test_unknown_delivery_raises_not_found() -> None:
    storage = Storage()
    command = MarkDelivered(
        delivery_id=uuid4(),
        courier_id=COURIER,
        message_id=uuid4(),
        correlation_id=uuid4(),
        tenant_id=TENANT,
    )

    with pytest.raises(DeliveryNotFoundError):
        await _handler(storage).handle(command)

    assert storage.commits == 0
