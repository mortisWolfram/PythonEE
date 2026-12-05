from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from modules.orders.domain.entities import Order, OrderItem
from modules.orders.domain.exceptions import OrderNotFoundError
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
from modules.orders.infrastructure.repository import SQLAlchemyOrderRepository

pytestmark = pytest.mark.integration


def _address() -> DeliveryAddress:
    return DeliveryAddress(
        country="RU",
        city="Москва",
        street="Тверская",
        building="1",
        apartment="10",
        postal_code="101000",
    )


def _order(*, two_sellers: bool = False) -> Order:
    items = [
        OrderItem(
            product_id=ProductId(uuid4()),
            seller_id=SellerId(uuid4()),
            name=ProductName("Widget"),
            quantity=2,
            unit_price=Money.of("100.00"),
        ),
    ]
    if two_sellers:
        items.append(
            OrderItem(
                product_id=ProductId(uuid4()),
                seller_id=SellerId(uuid4()),
                name=ProductName("Gadget"),
                quantity=1,
                unit_price=Money.of("50.00"),
            )
        )
    return Order.create(
        order_id=OrderId.generate(),
        customer_id=CustomerId(uuid4()),
        items=items,
        delivery_address=_address(),
        recipient=Recipient(name="Иван Иванов", phone="+79990000000"),
        comment="Позвонить за час",
        tenant_id="tenant-42",
    )


def _custom_order(
    *,
    customer_id: UUID,
    seller_ids: Sequence[UUID],
    status: OrderStatus = OrderStatus.CREATED,
    tenant_id: str | None = "tenant-42",
) -> Order:
    """Order built straight through the constructor (no domain events).

    Lets a test control ``status``/``tenant_id`` for ``list_page`` filters
    without going through the shipping behaviour.
    """
    items = [
        OrderItem(
            product_id=ProductId(uuid4()),
            seller_id=SellerId(seller_id),
            name=ProductName("Widget"),
            quantity=1,
            unit_price=Money.of("100.00"),
        )
        for seller_id in seller_ids
    ]
    return Order(
        id=OrderId.generate(),
        customer_id=CustomerId(customer_id),
        items=items,
        status=status,
        created_at=datetime.now(UTC),
        delivery_address=_address(),
        recipient=Recipient(name="Иван Иванов", phone="+79990000000"),
        tenant_id=tenant_id,
    )


async def test_add_then_get_roundtrip(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    order = _order(two_sellers=True)
    order.pull_events()  # discard OrderPlaced

    async with session_factory() as session:
        repo = SQLAlchemyOrderRepository(session)
        await repo.add(order)
        await session.commit()

    async with session_factory() as session:
        repo = SQLAlchemyOrderRepository(session)
        loaded = await repo.get(order.id)

    assert loaded is not None
    assert loaded.id == order.id
    assert loaded.customer_id == order.customer_id
    assert loaded.tenant_id == "tenant-42"
    assert loaded.status is OrderStatus.CREATED
    assert loaded.shipped_at is None
    assert loaded.delivery_address == order.delivery_address
    assert loaded.recipient == order.recipient
    assert loaded.comment == "Позвонить за час"
    assert len(loaded.items) == 2
    assert {i.product_id for i in loaded.items} == {i.product_id for i in order.items}
    assert {i.name for i in loaded.items} == {
        ProductName("Widget"),
        ProductName("Gadget"),
    }
    assert all(i.shipped is False for i in loaded.items)
    assert loaded.total_amount() == order.total_amount()


async def test_get_unknown_returns_none(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        repo = SQLAlchemyOrderRepository(session)
        assert await repo.get(OrderId(uuid4())) is None


async def test_get_or_raise_unknown_raises(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        repo = SQLAlchemyOrderRepository(session)
        with pytest.raises(OrderNotFoundError):
            await repo.get_or_raise(OrderId(uuid4()))


async def test_update_after_ship(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    order = _order()
    (seller,) = order.sellers()
    order.pull_events()

    async with session_factory() as session:
        repo = SQLAlchemyOrderRepository(session)
        await repo.add(order)
        await session.commit()

    async with session_factory() as session:
        repo = SQLAlchemyOrderRepository(session)
        loaded = await repo.get_or_raise(order.id)
        loaded.ship(seller)
        await repo.update(loaded)
        await session.commit()

    async with session_factory() as session:
        repo = SQLAlchemyOrderRepository(session)
        reloaded = await repo.get_or_raise(order.id)

    assert reloaded.status is OrderStatus.SHIPPED
    assert reloaded.shipped_at is not None
    assert all(i.shipped is True for i in reloaded.items)
    assert reloaded.delivery_address == order.delivery_address
    assert reloaded.recipient == order.recipient


async def test_list_page_seller_exists_returns_each_order_once(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seller = uuid4()
    other = uuid4()
    two_items_of_seller = _custom_order(customer_id=uuid4(), seller_ids=[seller, seller])
    shared = _custom_order(customer_id=uuid4(), seller_ids=[seller, other])
    foreign = _custom_order(customer_id=uuid4(), seller_ids=[other])

    async with session_factory() as session:
        repo = SQLAlchemyOrderRepository(session)
        for order in (two_items_of_seller, shared, foreign):
            await repo.add(order)
        await session.commit()

    async with session_factory() as session:
        repo = SQLAlchemyOrderRepository(session)
        items, total = await repo.list_page(
            page=1,
            page_size=10,
            seller_id=SellerId(seller),
        )

    # EXISTS: an order with two items of one seller and the shared order —
    # each exactly once; the foreign order is not returned at all.
    assert total == 2
    ids = [order.id for order in items]
    assert len(ids) == len(set(ids))
    assert set(ids) == {two_items_of_seller.id, shared.id}
    # The aggregate comes back whole, together with its items.
    assert all(len(order.items) >= 1 for order in items)

    # Pagination does not change ``total`` and does not duplicate orders.
    async with session_factory() as session:
        repo = SQLAlchemyOrderRepository(session)
        first, first_total = await repo.list_page(
            page=1,
            page_size=1,
            seller_id=SellerId(seller),
        )
        second, second_total = await repo.list_page(
            page=2,
            page_size=1,
            seller_id=SellerId(seller),
        )

    assert first_total == second_total == 2
    assert len(first) == 1
    assert len(second) == 1
    assert first[0].id != second[0].id
    assert {first[0].id, second[0].id} == {two_items_of_seller.id, shared.id}


async def test_list_page_filters_by_customer_status_and_tenant(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    customer_a = uuid4()
    customer_b = uuid4()
    seller = uuid4()

    a_created = _custom_order(
        customer_id=customer_a,
        seller_ids=[seller],
        status=OrderStatus.CREATED,
        tenant_id="tenant-1",
    )
    a_shipped = _custom_order(
        customer_id=customer_a,
        seller_ids=[seller],
        status=OrderStatus.SHIPPED,
        tenant_id="tenant-1",
    )
    b_created = _custom_order(
        customer_id=customer_b,
        seller_ids=[seller],
        status=OrderStatus.CREATED,
        tenant_id="tenant-1",
    )
    other_tenant = _custom_order(
        customer_id=customer_a,
        seller_ids=[seller],
        status=OrderStatus.CREATED,
        tenant_id="tenant-2",
    )
    global_order = _custom_order(
        customer_id=customer_a,
        seller_ids=[seller],
        status=OrderStatus.CREATED,
        tenant_id=None,
    )

    async with session_factory() as session:
        repo = SQLAlchemyOrderRepository(session)
        for order in (
            a_created,
            a_shipped,
            b_created,
            other_tenant,
            global_order,
        ):
            await repo.add(order)
        await session.commit()

    async with session_factory() as session:
        repo = SQLAlchemyOrderRepository(session)
        by_customer, customer_total = await repo.list_page(
            page=1,
            page_size=50,
            customer_id=CustomerId(customer_a),
        )
        by_status, status_total = await repo.list_page(
            page=1,
            page_size=50,
            status=OrderStatus.SHIPPED,
        )
        by_tenant, tenant_total = await repo.list_page(
            page=1,
            page_size=50,
            tenant_id="tenant-1",
        )
        combined, combined_total = await repo.list_page(
            page=1,
            page_size=50,
            customer_id=CustomerId(customer_a),
            status=OrderStatus.CREATED,
            tenant_id="tenant-1",
        )

    # customer_a: created + shipped + foreign tenant + global.
    assert customer_total == 4
    assert {order.id for order in by_customer} == {
        a_created.id,
        a_shipped.id,
        other_tenant.id,
        global_order.id,
    }

    assert status_total == 1
    assert by_status[0].id == a_shipped.id

    # tenant-1 sees own-tenant orders + tenant-less orders, but not tenant-2.
    assert tenant_total == 4
    assert {order.id for order in by_tenant} == {
        a_created.id,
        a_shipped.id,
        b_created.id,
        global_order.id,
    }

    # Combined filters: customer_a + created + tenant-1.
    assert combined_total == 2
    assert {order.id for order in combined} == {a_created.id, global_order.id}


async def test_get_for_update_returns_aggregate_and_update_persists_version(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    order = _order()
    (seller,) = order.sellers()
    order.pull_events()

    async with session_factory() as session:
        repo = SQLAlchemyOrderRepository(session)
        await repo.add(order)
        await session.commit()

    async with session_factory() as session:
        repo = SQLAlchemyOrderRepository(session)
        locked = await repo.get_for_update(order.id)

        assert locked is not None
        assert locked.id == order.id
        assert locked.customer_id == order.customer_id
        assert locked.tenant_id == "tenant-42"
        assert len(locked.items) == 2
        assert locked.version == 1

        locked.ship(seller)
        assert locked.version == 2
        await repo.update(locked)
        await session.commit()

    async with session_factory() as session:
        repo = SQLAlchemyOrderRepository(session)
        reloaded = await repo.get_or_raise(order.id)

    # ``update`` persists version together with the status, breaking nothing.
    assert reloaded.version == 2
    assert reloaded.status is OrderStatus.SHIPPED
    assert reloaded.shipped_at is not None
    assert all(i.shipped is True for i in reloaded.items)


async def test_get_for_update_unknown_returns_none(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        repo = SQLAlchemyOrderRepository(session)
        assert await repo.get_for_update(OrderId(uuid4())) is None
