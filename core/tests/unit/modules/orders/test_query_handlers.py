"""Unit tests for the orders read-side handlers (list + get).

The fakes mirror ``test_ship_order_handler.py``: an ``OrderRepository``
subclass records every call, and an ``OrderUnitOfWork`` subclass implements
the abstract transaction methods so the handlers run without a database.
"""

from __future__ import annotations

from types import TracebackType
from typing import Self, cast
from uuid import UUID, uuid4

import pytest

from modules.orders.application.queries import (
    GetOrder,
    ListOrders,
    OrderActor,
    Role,
)
from modules.orders.application.query_handlers import (
    GetOrderHandler,
    ListOrdersHandler,
)
from modules.orders.application.unit_of_work import OrderUnitOfWork
from modules.orders.domain.entities import Order, OrderItem
from modules.orders.domain.exceptions import AccessDeniedError, OrderNotFoundError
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

SELLER_ID = UUID("5f5f5f5f-5f5f-4f5f-8f5f-5f5f5f5f5f5f")
OTHER_SELLER_ID = UUID("6f6f6f6f-6f6f-4f6f-8f6f-6f6f6f6f6f6f")
CUSTOMER_ID = UUID("22222222-2222-4222-8222-222222222222")
OTHER_CUSTOMER_ID = UUID("33333333-3333-4333-8333-333333333333")
TENANT_ID = "tenant-1"
FOREIGN_TENANT_ID = "tenant-2"


#  fakes


class _FakeOrderRepository(OrderRepository):
    def __init__(self) -> None:
        self.orders: dict[UUID, Order] = {}
        self.list_calls: list[dict[str, object]] = []
        self.get_calls: list[OrderId] = []
        self.list_result: tuple[list[Order], int] = ([], 0)

    async def add(self, order: Order) -> None:
        self.orders[order.id.value] = order

    async def update(self, order: Order) -> None:
        self.orders[order.id.value] = order

    async def get(self, id: OrderId) -> Order | None:
        self.get_calls.append(id)
        return self.orders.get(id.value)

    async def get_or_raise(self, id: OrderId) -> Order:
        order = await self.get(id)
        if order is None:
            raise OrderNotFoundError(str(id))
        return order

    async def get_for_update(self, id: OrderId) -> Order | None:
        return self.orders.get(id.value)

    async def list_page(
        self,
        *,
        page: int,
        page_size: int,
        customer_id: CustomerId | None = None,
        seller_id: SellerId | None = None,
        status: OrderStatus | None = None,
        tenant_id: str | None = None,
    ) -> tuple[list[Order], int]:
        self.list_calls.append(
            {
                "page": page,
                "page_size": page_size,
                "customer_id": customer_id,
                "seller_id": seller_id,
                "status": status,
                "tenant_id": tenant_id,
            }
        )
        return self.list_result


class _FakeOutboxRepository(OutboxRepository):
    def __init__(self) -> None:
        self.messages: list[OutboxMessage] = []

    async def add(self, message: OutboxMessage) -> None:
        self.messages.append(message)

    async def fetch_unpublished(
        self, *, limit: int, max_attempts: int = 10
    ) -> list[OutboxMessage]:
        return []

    async def mark_published(self, message_id: UUID) -> None:
        return None

    async def record_failure(self, message_id: UUID, error: str) -> None:
        return None


class _FakeUnitOfWork(OrderUnitOfWork):
    def __init__(self, repository: _FakeOrderRepository) -> None:
        self._repository = repository
        self._outbox = _FakeOutboxRepository()
        self.entered = 0
        self.commits = 0
        self.rollbacks = 0

    async def __aenter__(self) -> Self:
        self.entered += 1
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if exc_type is not None:
            self.rollbacks += 1

    @property
    def orders(self) -> OrderRepository:
        return self._repository

    @property
    def outbox(self) -> OutboxRepository:
        return self._outbox

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1


class _Harness:
    """Handlers wired to one fake repository, tracking every created UoW."""

    def __init__(self) -> None:
        self.repository = _FakeOrderRepository()
        self.uows: list[_FakeUnitOfWork] = []
        self.list_handler = ListOrdersHandler(self._make_uow)
        self.get_handler = GetOrderHandler(self._make_uow)

    def _make_uow(self) -> _FakeUnitOfWork:
        uow = _FakeUnitOfWork(self.repository)
        self.uows.append(uow)
        return uow


#  helpers


def _seller_actor() -> OrderActor:
    return OrderActor(role="seller", user_id=SELLER_ID, tenant_id=TENANT_ID)


def _customer_actor() -> OrderActor:
    return OrderActor(role="customer", user_id=CUSTOMER_ID, tenant_id=TENANT_ID)


def _order(
    *,
    customer_id: UUID = CUSTOMER_ID,
    seller_ids: tuple[UUID, ...] = (SELLER_ID,),
    tenant_id: str | None = None,
) -> Order:
    order = Order.create(
        order_id=OrderId.generate(),
        customer_id=CustomerId(customer_id),
        items=[
            OrderItem(
                product_id=ProductId(uuid4()),
                seller_id=SellerId(seller),
                name=ProductName("Widget"),
                quantity=1,
                unit_price=Money.of("100.00"),
            )
            for seller in seller_ids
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
    return order


def _store(harness: _Harness, order: Order) -> Order:
    harness.repository.orders[order.id.value] = order
    return order


#  ListOrdersHandler


async def test_list_seller_scope_is_forced_from_identity() -> None:
    harness = _Harness()
    harness.repository.list_result = ([_order()], 1)

    page = await harness.list_handler.handle(ListOrders(actor=_seller_actor()))

    assert page.total == 1
    (call,) = harness.repository.list_calls
    assert call["seller_id"] == SellerId(SELLER_ID)
    assert call["customer_id"] is None
    assert call["tenant_id"] == TENANT_ID
    assert call["status"] is None


async def test_list_customer_scope_is_forced_from_identity() -> None:
    harness = _Harness()
    harness.repository.list_result = ([_order()], 1)

    page = await harness.list_handler.handle(ListOrders(actor=_customer_actor()))

    assert page.total == 1
    (call,) = harness.repository.list_calls
    assert call["customer_id"] == CustomerId(CUSTOMER_ID)
    assert call["seller_id"] is None
    assert call["tenant_id"] == TENANT_ID


async def test_list_query_scope_is_ignored_in_favour_of_identity() -> None:
    """The owner filter comes from the actor, never from query input."""
    harness = _Harness()

    await harness.list_handler.handle(
        ListOrders(
            actor=_seller_actor(),
            customer_id=OTHER_CUSTOMER_ID,
            seller_id=OTHER_SELLER_ID,
        )
    )

    (call,) = harness.repository.list_calls
    assert call["seller_id"] == SellerId(SELLER_ID)
    assert call["customer_id"] is None


async def test_list_courier_is_denied_before_opening_uow() -> None:
    harness = _Harness()
    actor = OrderActor(role="courier", user_id=uuid4(), tenant_id=TENANT_ID)

    with pytest.raises(AccessDeniedError):
        await harness.list_handler.handle(ListOrders(actor=actor))

    assert harness.repository.list_calls == []
    assert harness.uows == []


async def test_list_unknown_role_is_denied() -> None:
    harness = _Harness()
    actor = OrderActor(role=cast(Role, "admin"), user_id=uuid4(), tenant_id=TENANT_ID)

    with pytest.raises(AccessDeniedError):
        await harness.list_handler.handle(ListOrders(actor=actor))

    assert harness.repository.list_calls == []
    assert harness.uows == []


@pytest.mark.parametrize(
    ("wire_status", "expected"),
    [
        ("new", OrderStatus.CREATED),
        ("partially_shipped", OrderStatus.PARTIALLY_SHIPPED),
        ("shipped", OrderStatus.SHIPPED),
        ("delivered", OrderStatus.DELIVERED),
    ],
)
async def test_list_status_filter_maps_wire_status_to_internal(
    wire_status: str,
    expected: OrderStatus,
) -> None:
    harness = _Harness()

    await harness.list_handler.handle(ListOrders(actor=_seller_actor(), status=wire_status))

    (call,) = harness.repository.list_calls
    assert call["status"] is expected


async def test_list_delivered_filters_repository_and_returns_its_page() -> None:
    harness = _Harness()
    delivered = _order()
    delivered.status = OrderStatus.DELIVERED
    harness.repository.list_result = ([delivered], 1)

    page = await harness.list_handler.handle(
        ListOrders(actor=_seller_actor(), status="delivered", page=2, page_size=5)
    )

    assert page.items == [delivered]
    assert page.total == 1
    (call,) = harness.repository.list_calls
    assert call["status"] is OrderStatus.DELIVERED
    assert call["page"] == 2
    assert call["page_size"] == 5


async def test_list_pagination_is_forwarded_and_returned() -> None:
    harness = _Harness()
    order = _order()
    harness.repository.list_result = ([order], 42)

    page = await harness.list_handler.handle(
        ListOrders(actor=_seller_actor(), page=3, page_size=7)
    )

    assert page.page == 3
    assert page.page_size == 7
    assert page.total == 42
    assert page.items == [order]
    (call,) = harness.repository.list_calls
    assert call["page"] == 3
    assert call["page_size"] == 7


#  GetOrderHandler


async def test_get_missing_order_raises_not_found() -> None:
    harness = _Harness()

    with pytest.raises(OrderNotFoundError):
        await harness.get_handler.handle(GetOrder(actor=_seller_actor(), order_id=uuid4()))

    assert len(harness.repository.get_calls) == 1


async def test_get_foreign_tenant_order_is_not_found() -> None:
    harness = _Harness()
    order = _store(harness, _order(tenant_id=FOREIGN_TENANT_ID))

    with pytest.raises(OrderNotFoundError):
        await harness.get_handler.handle(
            GetOrder(actor=_seller_actor(), order_id=order.id.value)
        )


async def test_get_customer_foreign_order_is_denied() -> None:
    harness = _Harness()
    order = _store(harness, _order(customer_id=OTHER_CUSTOMER_ID, tenant_id=TENANT_ID))

    with pytest.raises(AccessDeniedError):
        await harness.get_handler.handle(
            GetOrder(actor=_customer_actor(), order_id=order.id.value)
        )


async def test_get_seller_without_own_items_is_denied() -> None:
    harness = _Harness()
    order = _store(harness, _order(seller_ids=(OTHER_SELLER_ID,), tenant_id=TENANT_ID))

    with pytest.raises(AccessDeniedError):
        await harness.get_handler.handle(
            GetOrder(actor=_seller_actor(), order_id=order.id.value)
        )


async def test_get_seller_with_own_item_returns_order() -> None:
    harness = _Harness()
    order = _store(
        harness,
        _order(seller_ids=(OTHER_SELLER_ID, SELLER_ID), tenant_id=TENANT_ID),
    )

    result = await harness.get_handler.handle(
        GetOrder(actor=_seller_actor(), order_id=order.id.value)
    )

    assert result is order


async def test_get_customer_own_order_returns_order() -> None:
    harness = _Harness()
    order = _store(harness, _order(tenant_id=TENANT_ID))

    result = await harness.get_handler.handle(
        GetOrder(actor=_customer_actor(), order_id=order.id.value)
    )

    assert result is order


async def test_get_unknown_role_is_denied() -> None:
    harness = _Harness()
    order = _store(harness, _order(tenant_id=TENANT_ID))
    actor = OrderActor(role=cast(Role, "admin"), user_id=uuid4(), tenant_id=TENANT_ID)

    with pytest.raises(AccessDeniedError):
        await harness.get_handler.handle(GetOrder(actor=actor, order_id=order.id.value))


async def test_get_courier_is_denied_before_opening_uow() -> None:
    harness = _Harness()
    actor = OrderActor(role="courier", user_id=uuid4(), tenant_id=TENANT_ID)

    with pytest.raises(AccessDeniedError):
        await harness.get_handler.handle(GetOrder(actor=actor, order_id=uuid4()))

    assert harness.repository.get_calls == []
    assert harness.uows == []


async def test_get_tenantless_order_is_visible_to_any_tenant() -> None:
    harness = _Harness()
    order = _store(harness, _order(tenant_id=None))

    result = await harness.get_handler.handle(
        GetOrder(actor=_seller_actor(), order_id=order.id.value)
    )

    assert result is order


async def test_get_without_actor_tenant_skips_tenant_check() -> None:
    """Documents current behaviour: the tenant check only applies when the
    actor carries a tenant (``actor.tenant_id is not None``)."""
    harness = _Harness()
    order = _store(harness, _order(tenant_id=FOREIGN_TENANT_ID))
    actor = OrderActor(role="seller", user_id=SELLER_ID, tenant_id=None)

    result = await harness.get_handler.handle(GetOrder(actor=actor, order_id=order.id.value))

    assert result is order
