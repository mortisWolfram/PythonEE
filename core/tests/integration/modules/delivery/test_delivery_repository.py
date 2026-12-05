from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from modules.delivery.domain.entities import Delivery
from modules.delivery.domain.value_objects import (
    Address,
    AssignmentMode,
    CourierId,
    DeliveryItem,
    DeliveryStatus,
    OrderId,
    Recipient,
)
from modules.delivery.infrastructure.repository import SQLAlchemyDeliveryRepository

pytestmark = pytest.mark.integration

BASE = datetime(2026, 1, 1, tzinfo=UTC)


def _address() -> Address:
    return Address(
        country="RU",
        city="Москва",
        street="Тверская",
        building="1",
        apartment="10",
        postal_code="101000",
    )


def _recipient() -> Recipient:
    return Recipient(name="Иван Иванов", phone="+79990000000")


def _items() -> list[DeliveryItem]:
    return [
        DeliveryItem(product_id=uuid4(), name="Widget", quantity=2),
        DeliveryItem(product_id=uuid4(), name="Gadget", quantity=1),
    ]


def _delivery(
    *,
    order_id: UUID | None = None,
    tenant_id: str | None = "tenant-1",
    created_at: datetime = BASE,
) -> Delivery:
    return Delivery.create(
        order_id=OrderId(order_id or uuid4()),
        address=_address(),
        recipient=_recipient(),
        items=_items(),
        tenant_id=tenant_id,
        now=created_at,
    )


def _assign(
    delivery: Delivery,
    courier_id: UUID,
    *,
    now: datetime = BASE + timedelta(minutes=1),
) -> None:
    delivery.assign(
        courier_id=CourierId(courier_id),
        mode=AssignmentMode.AUTO,
        assigned_by=None,
        now=now,
    )
    delivery.pull_events()


async def test_add_then_get_roundtrip(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    delivery = _delivery()

    async with session_factory() as session:
        repo = SQLAlchemyDeliveryRepository(session)
        await repo.add(delivery)
        await session.commit()

    async with session_factory() as session:
        repo = SQLAlchemyDeliveryRepository(session)
        loaded = await repo.get(delivery.id)

    assert loaded is not None
    assert loaded.id == delivery.id
    assert loaded.order_id == delivery.order_id
    assert loaded.status is DeliveryStatus.PENDING_ASSIGNMENT
    assert loaded.courier_id is None
    assert loaded.tenant_id == "tenant-1"
    assert loaded.address == delivery.address
    assert loaded.recipient == delivery.recipient
    assert loaded.items == delivery.items
    assert loaded.items_count == 2
    assert loaded.version == 1
    assert loaded.assigned_at is None


async def test_get_unknown_returns_none(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    from modules.delivery.domain.value_objects import DeliveryId

    async with session_factory() as session:
        repo = SQLAlchemyDeliveryRepository(session)
        assert await repo.get(DeliveryId(uuid4())) is None


async def test_assign_then_update_persists_assignment(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    delivery = _delivery()
    courier_id = uuid4()

    async with session_factory() as session:
        repo = SQLAlchemyDeliveryRepository(session)
        await repo.add(delivery)
        await session.commit()

    async with session_factory() as session:
        repo = SQLAlchemyDeliveryRepository(session)
        locked = await repo.get_for_update(delivery.id)
        assert locked is not None
        _assign(locked, courier_id)
        await repo.update(locked)
        await session.commit()

    async with session_factory() as session:
        repo = SQLAlchemyDeliveryRepository(session)
        reloaded = await repo.get(delivery.id)

    assert reloaded is not None
    assert reloaded.status is DeliveryStatus.ASSIGNED
    assert reloaded.courier_id == CourierId(courier_id)
    assert reloaded.assigned_at is not None
    assert reloaded.version == 2
    assert reloaded.assignment is not None
    assert reloaded.assignment.mode is AssignmentMode.AUTO
    assert reloaded.assignment.assigned_by is None


async def test_get_by_order_id(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    order_id = uuid4()
    delivery = _delivery(order_id=order_id)

    async with session_factory() as session:
        repo = SQLAlchemyDeliveryRepository(session)
        await repo.add(delivery)
        await session.commit()

    async with session_factory() as session:
        repo = SQLAlchemyDeliveryRepository(session)
        found = await repo.get_by_order_id(OrderId(order_id))
        missing = await repo.get_by_order_id(OrderId(uuid4()))

    assert found is not None
    assert found.id == delivery.id
    assert missing is None


async def test_list_page_filters_and_orders(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    courier_a = uuid4()
    courier_b = uuid4()
    old = _delivery(created_at=BASE)
    middle = _delivery(created_at=BASE + timedelta(days=1))
    newest = _delivery(created_at=BASE + timedelta(days=2))
    foreign = _delivery(tenant_id="tenant-2", created_at=BASE)
    global_delivery = _delivery(tenant_id=None, created_at=BASE)

    assigned_to_a = _delivery(created_at=BASE + timedelta(days=3))
    assigned_to_a.assign(
        courier_id=CourierId(courier_a),
        mode=AssignmentMode.MANUAL,
        assigned_by=uuid4(),
        now=BASE,
    )
    assigned_to_a.pull_events()
    delivered_a = _delivery(created_at=BASE + timedelta(days=4))
    _assign(delivered_a, courier_a)
    delivered_a.complete(BASE)
    delivered_a.pull_events()
    assigned_to_b = _delivery(created_at=BASE + timedelta(days=5))
    _assign(assigned_to_b, courier_b)

    async with session_factory() as session:
        repo = SQLAlchemyDeliveryRepository(session)
        for delivery in (
            old,
            middle,
            newest,
            foreign,
            global_delivery,
            assigned_to_a,
            delivered_a,
            assigned_to_b,
        ):
            await repo.add(delivery)
        await session.commit()

    async with session_factory() as session:
        repo = SQLAlchemyDeliveryRepository(session)
        page, total = await repo.list_page(
            page=1,
            page_size=10,
            tenant_id="tenant-1",
        )
        courier_page, courier_total = await repo.list_page(
            page=1,
            page_size=10,
            courier_id=CourierId(courier_a),
        )
        delivered_page, delivered_total = await repo.list_page(
            page=1,
            page_size=10,
            status=DeliveryStatus.DELIVERED,
        )
        first, _ = await repo.list_page(page=1, page_size=3, tenant_id="tenant-1")
        second, _ = await repo.list_page(page=2, page_size=3, tenant_id="tenant-1")

    # tenant-1 + global; tenant-2 is hidden.
    assert total == 7
    assert foreign.id not in {delivery.id for delivery in page}
    assert [delivery.created_at for delivery in first] == sorted(
        [delivery.created_at for delivery in first], reverse=True
    )
    assert len(first) == 3
    assert len(second) == 3
    assert {delivery.id for delivery in first}.isdisjoint(
        {delivery.id for delivery in second}
    )

    assert courier_total == 2
    assert {delivery.id for delivery in courier_page} == {
        assigned_to_a.id,
        delivered_a.id,
    }

    assert delivered_total == 1
    assert delivered_page[0].id == delivered_a.id


async def test_count_active_by_courier_counts_assigned_and_picked_up(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    courier = uuid4()
    other = uuid4()

    assigned = _delivery(created_at=BASE)
    _assign(assigned, courier)
    picked_up = _delivery(created_at=BASE + timedelta(days=1))
    _assign(picked_up, courier)
    picked_up.pick_up(BASE)
    picked_up.pull_events()
    delivered = _delivery(created_at=BASE + timedelta(days=2))
    _assign(delivered, courier)
    delivered.complete(BASE)
    delivered.pull_events()
    pending = _delivery(created_at=BASE)
    other_active = _delivery(created_at=BASE)
    _assign(other_active, other)
    foreign = _delivery(tenant_id="tenant-2", created_at=BASE)
    _assign(foreign, courier)

    async with session_factory() as session:
        repo = SQLAlchemyDeliveryRepository(session)
        for delivery in (
            assigned,
            picked_up,
            delivered,
            pending,
            other_active,
            foreign,
        ):
            await repo.add(delivery)
        await session.commit()

    async with session_factory() as session:
        repo = SQLAlchemyDeliveryRepository(session)
        all_tenants = await repo.count_active_by_courier()
        tenant = await repo.count_active_by_courier("tenant-1")

    # delivered / pending are not active; assigned + picked_up are.
    assert all_tenants[courier] == 3  # assigned, picked_up, foreign
    assert all_tenants[other] == 1
    # Foreign-tenant deliveries are excluded for a tenant-scoped count.
    assert tenant[courier] == 2
    assert tenant[other] == 1


async def test_list_pending_assignment_oldest_first(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    older = _delivery(created_at=BASE)
    newer = _delivery(created_at=BASE + timedelta(days=1))
    assigned = _delivery(created_at=BASE)
    _assign(assigned, uuid4())

    async with session_factory() as session:
        repo = SQLAlchemyDeliveryRepository(session)
        for delivery in (newer, older, assigned):
            await repo.add(delivery)
        await session.commit()

    async with session_factory() as session:
        repo = SQLAlchemyDeliveryRepository(session)
        pending = await repo.list_pending_assignment(10)
        limited = await repo.list_pending_assignment(1)

    assert [delivery.id for delivery in pending] == [older.id, newer.id]
    assert [delivery.id for delivery in limited] == [older.id]
