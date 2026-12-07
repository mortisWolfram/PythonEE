from __future__ import annotations

from collections.abc import Sequence
from dataclasses import fields
from decimal import Decimal
from types import TracebackType
from typing import Self
from uuid import UUID, uuid4

import pytest

from modules.orders.application.commands import CreateOrder, CreateOrderItemInput
from modules.orders.application.exceptions import (
    CurrencyMismatchError,
    InsufficientStockError,
    ProductNotFoundError,
)
from modules.orders.application.handlers import CreateOrderHandler
from modules.orders.application.ports import CatalogProductSnapshot
from modules.orders.application.unit_of_work import OrderUnitOfWork
from modules.orders.domain.entities import Order, OrderItem
from modules.orders.domain.exceptions import (
    EmptyOrderError,
    InvalidOrderItemError,
)
from modules.orders.domain.repository import OrderRepository
from modules.orders.domain.value_objects import (
    CustomerId,
    DeliveryAddress,
    Money,
    OrderId,
    ProductId,
    ProductName,
    Recipient,
    SellerId,
)
from shared.outbox.model import OutboxMessage
from shared.outbox.repository import OutboxRepository

# shared storage for the fake UoW


class _Storage:
    def __init__(self) -> None:
        self.orders: dict[UUID, Order] = {}
        self.messages: list[OutboxMessage] = []
        self.commits = 0
        self.rollbacks = 0
        self.conflict_on_add = False
        self.conflict_on_commit = False
        # Set to a non-IntegrityError to emulate an infrastructure failure
        # (DB down, network blip, ...) instead of a unique-constraint clash.
        self.fail_commit_with: Exception | None = None


class _FakeOrderRepository(OrderRepository):
    def __init__(self, storage: _Storage) -> None:
        self._s = storage

    async def add(self, order: Order) -> None:
        self._s.orders[order.id.value] = order
        if self._s.conflict_on_add:
            from sqlalchemy.exc import IntegrityError

            raise IntegrityError("INSERT", {}, Exception("duplicate order id"))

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

    async def fetch_unpublished(self, *, limit: int, max_attempts: int = 10):  # type: ignore[override]
        return []

    async def mark_published(self, message_id: UUID) -> None:
        return None

    async def record_failure(self, message_id: UUID, error: str) -> None:
        return None


class _FakeUoW(OrderUnitOfWork):
    """In-memory transaction: state is snapshotted on enter and restored on
    a raised exit, mirroring what a real ``ROLLBACK`` does."""

    def __init__(self, storage: _Storage) -> None:
        self._storage = storage
        self._orders = _FakeOrderRepository(storage)
        self._outbox = _FakeOutboxRepository(storage)
        self._snapshot_orders: dict[UUID, Order] = {}
        self._snapshot_messages: list[OutboxMessage] = []

    async def __aenter__(self) -> Self:
        self._snapshot_orders = dict(self._storage.orders)
        self._snapshot_messages = list(self._storage.messages)
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if exc_type is not None:
            self._storage.rollbacks += 1
            self._storage.orders.clear()
            self._storage.orders.update(self._snapshot_orders)
            self._storage.messages.clear()
            self._storage.messages.extend(self._snapshot_messages)

    @property
    def orders(self) -> OrderRepository:
        return self._orders

    @property
    def outbox(self) -> OutboxRepository:
        return self._outbox

    async def commit(self) -> None:
        if self._storage.fail_commit_with is not None:
            raise self._storage.fail_commit_with
        if self._storage.conflict_on_commit:
            from sqlalchemy.exc import IntegrityError

            raise IntegrityError("COMMIT", {}, Exception("duplicate order id"))
        self._storage.commits += 1

    async def rollback(self) -> None:
        self._storage.rollbacks += 1
        self._storage.messages.clear()


class _FakeCatalog:
    def __init__(self, snapshots: Sequence[CatalogProductSnapshot]) -> None:
        self._snapshots = {snapshot.product_id: snapshot for snapshot in snapshots}
        self.calls: list[tuple[tuple[UUID, ...], str | None]] = []

    async def get_many(
        self,
        product_ids: Sequence[UUID],
        tenant_id: str | None,
    ) -> dict[UUID, CatalogProductSnapshot]:
        self.calls.append((tuple(product_ids), tenant_id))
        return {
            product_id: self._snapshots[product_id]
            for product_id in product_ids
            if product_id in self._snapshots
        }


class _TenantAwareFakeCatalog(_FakeCatalog):
    """Fake catalog mirroring the documented tenant semantics of the port.

    A product is visible when it belongs to the requested tenant or has no
    tenant at all (global). SQL-level filtering is covered by the integration
    suite (``tests/integration/modules/catalog/test_product_repository.py``);
    this fake lets the checkout handler be tested against the same contract.
    """

    def __init__(
        self,
        snapshots: Sequence[CatalogProductSnapshot],
        tenants: dict[UUID, str | None],
    ) -> None:
        super().__init__(snapshots)
        self._tenants = tenants

    async def get_many(
        self,
        product_ids: Sequence[UUID],
        tenant_id: str | None,
    ) -> dict[UUID, CatalogProductSnapshot]:
        self.calls.append((tuple(product_ids), tenant_id))
        return {
            product_id: self._snapshots[product_id]
            for product_id in product_ids
            if product_id in self._snapshots
            and (tenant_id is None or self._tenants.get(product_id) in (None, tenant_id))
        }


# helpers


def _address() -> DeliveryAddress:
    return DeliveryAddress(
        country="RU",
        city="Москва",
        street="Тверская",
        building="1",
        apartment="10",
        postal_code="101000",
    )


def _recipient() -> Recipient:
    return Recipient(name="Иван Иванов", phone="+79990000000")


def _snapshot(
    product_id: UUID,
    *,
    seller_id: UUID | None = None,
    name: str = "Widget",
    unit_price: str = "100.00",
    currency: str = "RUB",
    available_quantity: int = 10,
) -> CatalogProductSnapshot:
    return CatalogProductSnapshot(
        product_id=product_id,
        seller_id=seller_id or uuid4(),
        name=name,
        unit_price=Decimal(unit_price),
        currency=currency,
        available_quantity=available_quantity,
    )


def _command(
    *,
    order_id: UUID | None = None,
    items: tuple[CreateOrderItemInput, ...] | None = None,
    comment: str | None = None,
) -> CreateOrder:
    return CreateOrder(
        message_id=uuid4(),
        correlation_id=uuid4(),
        tenant_id="tenant-1",
        order_id=order_id or uuid4(),
        customer_id=uuid4(),
        items=items
        if items is not None
        else (CreateOrderItemInput(product_id=uuid4(), quantity=2),),
        delivery_address=_address(),
        recipient=_recipient(),
        comment=comment,
    )


def _make_handler(
    storage: _Storage, catalog: _FakeCatalog
) -> CreateOrderHandler:
    return CreateOrderHandler(lambda: _FakeUoW(storage), catalog)


# tests


async def test_handle_persists_order_and_outbox() -> None:
    storage = _Storage()
    product_id = uuid4()
    seller_id = uuid4()
    catalog = _FakeCatalog([_snapshot(product_id, seller_id=seller_id)])
    handler = _make_handler(storage, catalog)
    command = _command(
        items=(CreateOrderItemInput(product_id=product_id, quantity=2),)
    )

    await handler.handle(command)

    assert len(storage.orders) == 1
    assert len(storage.messages) == 1
    assert storage.commits == 1
    assert storage.rollbacks == 0

    order = next(iter(storage.orders.values()))
    assert order.id.value == command.order_id
    assert order.delivery_address == command.delivery_address
    assert order.recipient == command.recipient
    (item,) = order.items
    assert item.seller_id.value == seller_id
    assert item.name == ProductName("Widget")
    # The catalog is the only source of price.
    assert item.unit_price == Money.of("100.00")

    msg = storage.messages[0]
    assert msg.event_type == "orders.events.order-placed"
    assert msg.aggregate_id == str(order.id.value)
    assert msg.payload["causation_id"] == str(command.message_id)
    assert msg.payload["correlation_id"] == str(command.correlation_id)
    assert msg.payload["tenant_id"] == "tenant-1"
    assert msg.payload["producer"] == "core.orders"

    body = msg.payload["payload"]
    assert body["orderId"] == str(command.order_id)
    assert body["customerId"] == str(command.customer_id)
    assert body["totalAmount"] == {"amount": "200.00", "currency": "RUB"}
    assert body["items"][0]["name"] == "Widget"
    assert body["deliveryAddress"]["postalCode"] == "101000"
    assert body["recipient"]["phone"] == "+79990000000"


async def test_catalog_is_read_once_for_all_items() -> None:
    storage = _Storage()
    first, second = uuid4(), uuid4()
    catalog = _FakeCatalog([_snapshot(first), _snapshot(second)])
    handler = _make_handler(storage, catalog)

    await handler.handle(
        _command(
            items=(
                CreateOrderItemInput(product_id=first, quantity=1),
                CreateOrderItemInput(product_id=second, quantity=1),
            )
        )
    )

    assert len(catalog.calls) == 1
    assert set(catalog.calls[0][0]) == {first, second}
    assert catalog.calls[0][1] == "tenant-1"


async def test_duplicates_are_merged_and_quantities_summed() -> None:
    storage = _Storage()
    product_id = uuid4()
    catalog = _FakeCatalog([_snapshot(product_id, available_quantity=10)])
    handler = _make_handler(storage, catalog)

    await handler.handle(
        _command(
            items=(
                CreateOrderItemInput(product_id=product_id, quantity=2),
                CreateOrderItemInput(product_id=product_id, quantity=3),
            )
        )
    )

    order = next(iter(storage.orders.values()))
    (item,) = order.items
    assert item.quantity == 5
    assert order.total_amount() == Money.of("500.00")


async def test_merged_quantity_above_limit_raises() -> None:
    storage = _Storage()
    product_id = uuid4()
    catalog = _FakeCatalog([_snapshot(product_id, available_quantity=2000)])
    handler = _make_handler(storage, catalog)

    with pytest.raises(InvalidOrderItemError):
        await handler.handle(
            _command(
                items=(
                    CreateOrderItemInput(product_id=product_id, quantity=600),
                    CreateOrderItemInput(product_id=product_id, quantity=500),
                )
            )
        )

    assert storage.orders == {}
    assert storage.commits == 0


async def test_handle_empty_items_raises_and_rolls_back() -> None:
    storage = _Storage()
    catalog = _FakeCatalog([])
    handler = _make_handler(storage, catalog)

    with pytest.raises(EmptyOrderError):
        await handler.handle(_command(items=()))

    assert storage.orders == {}
    assert storage.messages == []
    assert storage.commits == 0


async def test_missing_product_raises() -> None:
    storage = _Storage()
    catalog = _FakeCatalog([])
    handler = _make_handler(storage, catalog)

    with pytest.raises(ProductNotFoundError):
        await handler.handle(_command())

    assert storage.orders == {}
    assert storage.commits == 0


async def test_insufficient_stock_raises() -> None:
    storage = _Storage()
    product_id = uuid4()
    catalog = _FakeCatalog([_snapshot(product_id, available_quantity=1)])
    handler = _make_handler(storage, catalog)

    with pytest.raises(InsufficientStockError):
        await handler.handle(
            _command(
                items=(CreateOrderItemInput(product_id=product_id, quantity=2),)
            )
        )

    assert storage.orders == {}
    assert storage.commits == 0


async def test_currency_mismatch_raises() -> None:
    storage = _Storage()
    first, second = uuid4(), uuid4()
    catalog = _FakeCatalog(
        [
            _snapshot(first, currency="RUB"),
            _snapshot(second, currency="USD"),
        ]
    )
    handler = _make_handler(storage, catalog)

    with pytest.raises(CurrencyMismatchError):
        await handler.handle(
            _command(
                items=(
                    CreateOrderItemInput(product_id=first, quantity=1),
                    CreateOrderItemInput(product_id=second, quantity=1),
                )
            )
        )

    assert storage.orders == {}
    assert storage.commits == 0


async def test_duplicate_order_id_is_a_noop() -> None:
    storage = _Storage()
    product_id = uuid4()
    order_id = uuid4()
    catalog = _FakeCatalog([_snapshot(product_id)])
    handler = _make_handler(storage, catalog)

    existing = Order.create(
        order_id=OrderId(order_id),
        customer_id=CustomerId(uuid4()),
        items=[
            OrderItem(
                product_id=ProductId(product_id),
                seller_id=SellerId(uuid4()),
                name=ProductName("Existing"),
                quantity=1,
                unit_price=Money.of("1.00"),
            )
        ],
        delivery_address=_address(),
        recipient=_recipient(),
    )
    existing.pull_events()
    storage.orders[order_id] = existing

    await handler.handle(
        _command(
            order_id=order_id,
            items=(CreateOrderItemInput(product_id=product_id, quantity=1),),
        )
    )

    assert storage.orders == {order_id: existing}
    assert storage.messages == []
    assert storage.commits == 0


async def test_integrity_conflict_is_treated_as_duplicate() -> None:
    storage = _Storage()
    storage.conflict_on_add = True
    product_id = uuid4()
    order_id = uuid4()
    catalog = _FakeCatalog([_snapshot(product_id)])
    handler = _make_handler(storage, catalog)

    await handler.handle(
        _command(
            order_id=order_id,
            items=(CreateOrderItemInput(product_id=product_id, quantity=1),),
        )
    )

    assert order_id in storage.orders
    assert storage.messages == []
    assert storage.commits == 0


async def test_foreign_tenant_product_is_not_found() -> None:
    storage = _Storage()
    product_id = uuid4()
    catalog = _TenantAwareFakeCatalog([_snapshot(product_id)], {product_id: "tenant-2"})
    handler = _make_handler(storage, catalog)

    with pytest.raises(ProductNotFoundError):
        await handler.handle(
            _command(items=(CreateOrderItemInput(product_id=product_id, quantity=1),))
        )

    assert storage.orders == {}
    assert storage.messages == []
    assert storage.commits == 0


async def test_global_product_is_visible_to_any_tenant() -> None:
    storage = _Storage()
    product_id = uuid4()
    catalog = _TenantAwareFakeCatalog([_snapshot(product_id)], {product_id: None})
    handler = _make_handler(storage, catalog)

    await handler.handle(
        _command(items=(CreateOrderItemInput(product_id=product_id, quantity=1),))
    )

    assert len(storage.orders) == 1
    # The command tenant is forwarded to the catalog port.
    assert catalog.calls[0][1] == "tenant-1"


async def test_price_seller_and_name_come_from_catalog_snapshot() -> None:
    storage = _Storage()
    product_id = uuid4()
    seller_id = uuid4()
    catalog = _FakeCatalog(
        [
            _snapshot(
                product_id,
                seller_id=seller_id,
                name="Каталожный",
                unit_price="100.00",
            )
        ]
    )
    handler = _make_handler(storage, catalog)

    # The command deliberately carries no price/seller/name fields at all.
    command_fields = {field.name for field in fields(CreateOrder)}
    assert not command_fields & {
        "unit_price",
        "unitPrice",
        "seller_id",
        "sellerId",
        "name",
    }

    await handler.handle(
        _command(items=(CreateOrderItemInput(product_id=product_id, quantity=2),))
    )

    item = storage.messages[0].payload["payload"]["items"][0]
    assert item["unitPrice"] == {"amount": "100.00", "currency": "RUB"}
    assert item["sellerId"] == str(seller_id)
    assert item["name"] == "Каталожный"


async def test_total_amount_is_computed_by_server() -> None:
    storage = _Storage()
    first, second = uuid4(), uuid4()
    catalog = _FakeCatalog(
        [
            _snapshot(first, unit_price="100.00"),
            _snapshot(second, unit_price="50.00"),
        ]
    )
    handler = _make_handler(storage, catalog)

    await handler.handle(
        _command(
            items=(
                CreateOrderItemInput(product_id=first, quantity=2),
                CreateOrderItemInput(product_id=second, quantity=3),
            )
        )
    )

    # 2 x 100.00 + 3 x 50.00 = 350.00, computed from catalog prices only.
    order = next(iter(storage.orders.values()))
    assert order.total_amount() == Money.of("350.00")
    body = storage.messages[0].payload["payload"]
    assert body["totalAmount"] == {"amount": "350.00", "currency": "RUB"}


@pytest.mark.parametrize(
    "case", ["missing_product", "insufficient_stock", "currency_mismatch"]
)
async def test_checkout_errors_leave_no_order_and_no_event(case: str) -> None:
    storage = _Storage()
    first, second = uuid4(), uuid4()
    if case == "missing_product":
        catalog = _FakeCatalog([])
        items = (CreateOrderItemInput(product_id=first, quantity=1),)
        expected: type[Exception] = ProductNotFoundError
    elif case == "insufficient_stock":
        catalog = _FakeCatalog([_snapshot(first, available_quantity=1)])
        items = (CreateOrderItemInput(product_id=first, quantity=2),)
        expected = InsufficientStockError
    else:
        catalog = _FakeCatalog(
            [_snapshot(first, currency="RUB"), _snapshot(second, currency="USD")]
        )
        items = (
            CreateOrderItemInput(product_id=first, quantity=1),
            CreateOrderItemInput(product_id=second, quantity=1),
        )
        expected = CurrencyMismatchError
    handler = _make_handler(storage, catalog)

    with pytest.raises(expected):
        await handler.handle(_command(items=items))

    assert storage.orders == {}
    assert storage.messages == []
    assert storage.commits == 0


async def test_replaying_same_order_id_keeps_one_order_and_one_event() -> None:
    storage = _Storage()
    product_id = uuid4()
    order_id = uuid4()
    catalog = _FakeCatalog([_snapshot(product_id)])
    handler = _make_handler(storage, catalog)
    command = _command(
        order_id=order_id,
        items=(CreateOrderItemInput(product_id=product_id, quantity=1),),
    )

    await handler.handle(command)
    await handler.handle(command)

    assert len(storage.orders) == 1
    assert len(storage.messages) == 1  # no second order-placed event
    assert storage.commits == 1


async def test_integrity_conflict_at_commit_is_treated_as_duplicate() -> None:
    storage = _Storage()
    storage.conflict_on_commit = True
    product_id = uuid4()
    order_id = uuid4()
    catalog = _FakeCatalog([_snapshot(product_id)])
    handler = _make_handler(storage, catalog)

    # The fake keeps the row added before the failed commit; in production the
    # conflicting row belongs to the winning transaction and survives our
    # rollback, so the handler's re-check finds it and treats this as a replay.
    await handler.handle(
        _command(
            order_id=order_id,
            items=(CreateOrderItemInput(product_id=product_id, quantity=1),),
        )
    )

    assert order_id in storage.orders
    assert storage.messages == []  # outbox write was rolled back
    assert storage.rollbacks == 1
    assert storage.commits == 0


async def test_non_integrity_error_propagates_and_rolls_back_whole_uow() -> None:
    """A commit failure that is *not* an IntegrityError is not a duplicate.

    ``CreateOrderHandler`` only swallows ``IntegrityError`` (the unique
    ``order_id`` race). Any other infrastructure failure must bubble up and
    the whole unit of work — the order row *and* the outbox row — must be
    discarded, because the outbox message only exists inside that
    transaction (docs/architecture.md §5.4).
    """
    storage = _Storage()
    storage.fail_commit_with = RuntimeError("database is gone")
    product_id = uuid4()
    order_id = uuid4()
    catalog = _FakeCatalog([_snapshot(product_id)])
    handler = _make_handler(storage, catalog)

    with pytest.raises(RuntimeError, match="database is gone"):
        await handler.handle(
            _command(
                order_id=order_id,
                items=(CreateOrderItemInput(product_id=product_id, quantity=1),),
            )
        )

    assert storage.commits == 0
    assert storage.rollbacks == 1
    assert storage.orders == {}  # the aggregate write did not survive
    assert storage.messages == []  # neither did the outbox message
    # ...and the failure was not mistaken for a replayed order id: nothing
    # was recorded, so a genuine retry will be free to create the order.
