from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from _fakes import (
    FakeUnitOfWork,
    Storage,
    make_address,
    make_items,
    make_recipient,
)

from modules.delivery.application.commands import (
    ProjectOrderPlaced,
    ProjectOrderShipped,
)
from modules.delivery.application.handlers import (
    OrderPlacedProjectionHandler,
    OrderShippedProjectionHandler,
)
from modules.delivery.domain.value_objects import DeliveryStatus

TENANT = "tenant-1"
NOW = datetime(2026, 1, 1, tzinfo=UTC)
SHIPPED_AT = NOW + timedelta(days=1)


def _placed(order_id=None, *, tenant_id: str | None = TENANT) -> ProjectOrderPlaced:
    return ProjectOrderPlaced(
        order_id=order_id or uuid4(),
        tenant_id=tenant_id,
        address=make_address(),
        recipient=make_recipient(),
        items=tuple(make_items()),
    )


def _shipped(
    order_id,
    *,
    tenant_id: str | None = TENANT,
    order_status: str = "shipped",
) -> ProjectOrderShipped:
    return ProjectOrderShipped(
        order_id=order_id,
        tenant_id=tenant_id,
        order_status=order_status,
        shipped_at=SHIPPED_AT,
    )


def _placed_handler(storage: Storage) -> OrderPlacedProjectionHandler:
    return OrderPlacedProjectionHandler(lambda: FakeUnitOfWork(storage))


def _shipped_handler(storage: Storage) -> OrderShippedProjectionHandler:
    return OrderShippedProjectionHandler(lambda: FakeUnitOfWork(storage))


async def test_placed_only_stores_snapshot_without_delivery() -> None:
    storage = Storage()
    command = _placed()

    created = await _placed_handler(storage).handle(command)

    assert created is None
    assert storage.deliveries == {}
    snapshot = storage.projections[command.order_id]
    assert snapshot.is_complete
    assert snapshot.order_status is None
    assert storage.commits == 1


async def test_shipped_after_placed_creates_pending_delivery() -> None:
    storage = Storage()
    placed = _placed()
    await _placed_handler(storage).handle(placed)

    created = await _shipped_handler(storage).handle(
        _shipped(placed.order_id)
    )

    assert created is not None
    assert len(storage.deliveries) == 1
    (delivery,) = storage.deliveries.values()
    assert delivery.id.value == created
    assert delivery.order_id.value == placed.order_id
    assert delivery.status is DeliveryStatus.PENDING_ASSIGNMENT
    assert delivery.tenant_id == TENANT
    assert delivery.courier_id is None
    assert delivery.items == list(placed.items)
    assert delivery.address == placed.address
    assert delivery.recipient == placed.recipient
    # Creation happens on an inbound event: no domain event of its own.
    assert storage.messages == []
    assert storage.commits == 2


async def test_placed_after_shipped_creates_delivery_for_out_of_order_events() -> None:
    storage = Storage()
    order_id = uuid4()

    first = await _shipped_handler(storage).handle(_shipped(order_id))
    assert first is None
    assert storage.deliveries == {}

    created = await _placed_handler(storage).handle(_placed(order_id))

    assert created is not None
    assert len(storage.deliveries) == 1


async def test_partially_shipped_does_not_create_delivery() -> None:
    storage = Storage()
    placed = _placed()
    await _placed_handler(storage).handle(placed)

    created = await _shipped_handler(storage).handle(
        _shipped(placed.order_id, order_status="partially_shipped")
    )

    assert created is None
    assert storage.deliveries == {}
    assert storage.projections[placed.order_id].order_status == "partially_shipped"


async def test_duplicate_shipped_does_not_create_second_delivery() -> None:
    storage = Storage()
    placed = _placed()
    await _placed_handler(storage).handle(placed)
    first = await _shipped_handler(storage).handle(_shipped(placed.order_id))
    assert first is not None

    second = await _shipped_handler(storage).handle(_shipped(placed.order_id))

    assert second is None
    assert len(storage.deliveries) == 1


async def test_partially_shipped_then_shipped_creates_delivery() -> None:
    """A later full ``shipped`` must create the delivery the partial one didn't."""
    storage = Storage()
    placed = _placed()
    await _placed_handler(storage).handle(placed)

    partial = await _shipped_handler(storage).handle(
        _shipped(placed.order_id, order_status="partially_shipped")
    )
    assert partial is None
    assert storage.deliveries == {}

    created = await _shipped_handler(storage).handle(_shipped(placed.order_id))

    assert created is not None
    assert len(storage.deliveries) == 1
    assert storage.projections[placed.order_id].order_status == "shipped"


async def test_replayed_order_placed_after_delivery_does_not_duplicate() -> None:
    """``order-placed`` replay after the delivery exists must not create a second one."""
    storage = Storage()
    placed = _placed()
    await _placed_handler(storage).handle(placed)
    created = await _shipped_handler(storage).handle(_shipped(placed.order_id))
    assert created is not None

    replayed = await _placed_handler(storage).handle(placed)

    assert replayed is None
    assert len(storage.deliveries) == 1


async def test_placed_merges_into_existing_snapshot() -> None:
    storage = Storage()
    order_id = uuid4()
    await _shipped_handler(storage).handle(
        _shipped(order_id, order_status="partially_shipped")
    )

    await _placed_handler(storage).handle(_placed(order_id))

    snapshot = storage.projections[order_id]
    assert snapshot.order_status == "partially_shipped"
    assert snapshot.shipped_at == SHIPPED_AT
    assert snapshot.address is not None
    assert snapshot.items is not None
