"""Unit tests for ``OrderDeliveryCompletedHandler``.

The fakes mirror ``test_ship_order_handler.py``: in-memory repositories plus an
``OrderUnitOfWork`` subclass, so the handler runs without Kafka or Postgres.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import TracebackType
from typing import Self
from uuid import UUID, uuid4

import pytest

from modules.orders.application.commands import CompleteOrderDelivery
from modules.orders.application.handlers import OrderDeliveryCompletedHandler
from modules.orders.application.unit_of_work import OrderUnitOfWork
from modules.orders.domain.entities import Order, OrderItem
from modules.orders.domain.exceptions import (
    CannotDeliverOrderError,
    OrderNotFoundError,
)
from modules.orders.domain.repository import OrderRepository
from modules.orders.domain.value_objects import (
    CustomerId,
    DeliveryAddress,
    Money,
    OrderId,
    OrderStatus,
    ProductId,
    ProductName,
    Recipient,
    SellerId,
)
from shared.outbox.model import OutboxMessage
from shared.outbox.repository import OutboxRepository


class _Storage:
    def __init__(self) -> None:
        self.orders: dict[UUID, Order] = {}
        self.messages: list[OutboxMessage] = []
        self.commits = 0
        self.rollbacks = 0


class _FakeOrderRepository(OrderRepository):
    def __init__(self, storage: _Storage) -> None:
        self._s = storage

    async def add(self, order: Order) -> None:
        self._s.orders[order.id.value] = order

    async def update(self, order: Order) -> None:
        self._s.orders[order.id.value] = order

    async def get(self, id: OrderId) -> Order | None:
        return self._s.orders.get(id.value)

    async def get_for_update(self, id: OrderId) -> Order | None:
        return self._s.orders.get(id.value)

    async def get_or_raise(self, id: OrderId) -> Order:
        order = await self.get(id)
        if order is None:
            raise LookupError(str(id.value))
        return order

    async def list_page(self, **kwargs: object) -> tuple[list[Order], int]:
        return [], 0


class _FakeOutboxRepository(OutboxRepository):
    def __init__(self, storage: _Storage) -> None:
        self._s = storage

    async def add(self, message: OutboxMessage) -> None:
        self._s.messages.append(message)

    async def fetch_unpublished(  # type: ignore[override]
        self, *, limit: int, max_attempts: int = 10
    ):
        return []

    async def mark_published(self, message_id: UUID) -> None:
        return None

    async def record_failure(self, message_id: UUID, error: str) -> None:
        return None


class _FakeUoW(OrderUnitOfWork):
    def __init__(self, storage: _Storage) -> None:
        self._storage = storage
        self._orders = _FakeOrderRepository(storage)
        self._outbox = _FakeOutboxRepository(storage)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if exc_type is not None:
            self._storage.rollbacks += 1

    @property
    def orders(self) -> OrderRepository:
        return self._orders

    @property
    def outbox(self) -> OutboxRepository:
        return self._outbox

    async def commit(self) -> None:
        self._storage.commits += 1

    async def rollback(self) -> None:
        self._storage.rollbacks += 1


def _seed_order(
    storage: _Storage,
    *,
    ship: bool = True,
    tenant_id: str | None = "tenant-1",
) -> Order:
    seller = SellerId(uuid4())
    order = Order.create(
        order_id=OrderId.generate(),
        customer_id=CustomerId(uuid4()),
        items=[
            OrderItem(
                product_id=ProductId(uuid4()),
                seller_id=seller,
                name=ProductName("Widget"),
                quantity=1,
                unit_price=Money.of("100.00"),
            )
        ],
        delivery_address=DeliveryAddress(
            country="RU",
            city="Москва",
            street="Тверская",
            building="1",
            postal_code="101000",
        ),
        recipient=Recipient(name="Иван Иванов", phone="+79990000000"),
        tenant_id=tenant_id,
    )
    order.pull_events()  # discard OrderPlaced from the seed
    if ship:
        order.ship(seller)
        order.pull_events()  # discard ship events
    storage.orders[order.id.value] = order
    return order


def _command(
    order: Order,
    *,
    courier_id: UUID | None = None,
    tenant_id: str | None = "tenant-1",
    delivered_at: datetime | None = None,
) -> CompleteOrderDelivery:
    return CompleteOrderDelivery(
        message_id=uuid4(),
        correlation_id=uuid4(),
        tenant_id=tenant_id,
        order_id=order.id.value,
        courier_id=courier_id or uuid4(),
        delivered_at=delivered_at or datetime.now(UTC),
    )


def _make_handler(storage: _Storage) -> OrderDeliveryCompletedHandler:
    return OrderDeliveryCompletedHandler(lambda: _FakeUoW(storage))


async def test_handle_delivers_and_emits_status_changed() -> None:
    storage = _Storage()
    order = _seed_order(storage)
    handler = _make_handler(storage)
    courier_id = uuid4()
    delivered_at = datetime.now(UTC)
    command = _command(order, courier_id=courier_id, delivered_at=delivered_at)

    await handler.handle(command)

    assert order.status is OrderStatus.DELIVERED
    assert order.delivered_at == delivered_at
    assert order.version == 3
    assert storage.commits == 1

    (message,) = storage.messages
    assert message.event_type == "orders.events.order-status-changed"
    assert message.topic == "orders.events.order-status-changed.v1"
    assert message.aggregate_id == str(order.id.value)
    assert message.payload["causation_id"] == str(command.message_id)
    assert message.payload["correlation_id"] == str(command.correlation_id)
    assert message.payload["tenant_id"] == "tenant-1"

    changed = message.payload["payload"]
    assert changed["orderId"] == str(order.id.value)
    assert changed["fromStatus"] == "shipped"
    assert changed["toStatus"] == "delivered"
    assert datetime.fromisoformat(
        changed["changedAt"].replace("Z", "+00:00")
    ) == delivered_at
    assert changed["changedBy"] == {"role": "courier", "id": str(courier_id)}
    assert changed["reason"] == "delivery_completed"
    assert changed["version"] == 3


async def test_duplicate_delivery_is_noop() -> None:
    storage = _Storage()
    order = _seed_order(storage)
    handler = _make_handler(storage)
    command = _command(order)
    await handler.handle(command)
    storage.messages.clear()
    commits_before = storage.commits

    await handler.handle(_command(order))

    assert storage.messages == []
    assert storage.commits == commits_before
    assert order.version == 3


async def test_not_shipped_order_raises() -> None:
    storage = _Storage()
    order = _seed_order(storage, ship=False)
    handler = _make_handler(storage)

    with pytest.raises(CannotDeliverOrderError):
        await handler.handle(_command(order))

    assert order.status is OrderStatus.CREATED
    assert storage.messages == []
    assert storage.commits == 0


async def test_unknown_order_raises() -> None:
    storage = _Storage()
    handler = _make_handler(storage)
    command = CompleteOrderDelivery(
        message_id=uuid4(),
        correlation_id=uuid4(),
        tenant_id="tenant-1",
        order_id=uuid4(),
        courier_id=uuid4(),
        delivered_at=datetime.now(UTC),
    )

    with pytest.raises(OrderNotFoundError):
        await handler.handle(command)

    assert storage.messages == []
    assert storage.commits == 0


async def test_foreign_tenant_is_not_found() -> None:
    storage = _Storage()
    order = _seed_order(storage, tenant_id="tenant-2")
    handler = _make_handler(storage)

    with pytest.raises(OrderNotFoundError):
        await handler.handle(_command(order, tenant_id="tenant-1"))

    assert order.status is OrderStatus.SHIPPED
    assert storage.messages == []
    assert storage.commits == 0


async def test_tenantless_order_accepts_any_tenant() -> None:
    storage = _Storage()
    order = _seed_order(storage, tenant_id=None)
    handler = _make_handler(storage)

    await handler.handle(_command(order, tenant_id="tenant-1"))

    assert order.status is OrderStatus.DELIVERED
    assert storage.commits == 1
