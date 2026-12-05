from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from modules.delivery.application.commands import (
    ProjectOrderPlaced,
    ProjectOrderShipped,
)
from modules.delivery.application.handlers import (
    OrderPlacedProjectionHandler,
    OrderShippedProjectionHandler,
)
from modules.delivery.domain.entities import OrderDeliverySnapshot
from modules.delivery.domain.value_objects import (
    Address,
    DeliveryItem,
    DeliveryStatus,
    OrderId,
    Recipient,
)
from modules.delivery.infrastructure.models import DeliveryModel
from modules.delivery.infrastructure.projection_repository import (
    SQLAlchemyDeliveryProjectionRepository,
)
from modules.delivery.infrastructure.unit_of_work import (
    SQLAlchemyDeliveryUnitOfWork,
)

pytestmark = pytest.mark.integration

BASE = datetime(2026, 1, 1, tzinfo=UTC)
SHIPPED_AT = BASE + timedelta(days=1)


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


def _placed(order_id, *, tenant_id: str | None = "tenant-1") -> ProjectOrderPlaced:
    return ProjectOrderPlaced(
        order_id=order_id,
        tenant_id=tenant_id,
        address=_address(),
        recipient=_recipient(),
        items=tuple(_items()),
    )


def _shipped(
    order_id,
    *,
    tenant_id: str | None = "tenant-1",
    order_status: str = "shipped",
) -> ProjectOrderShipped:
    return ProjectOrderShipped(
        order_id=order_id,
        tenant_id=tenant_id,
        order_status=order_status,
        shipped_at=SHIPPED_AT,
    )


async def test_projection_upsert_roundtrip(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    order_id = OrderId(uuid4())
    snapshot = OrderDeliverySnapshot(
        order_id=order_id,
        tenant_id="tenant-1",
        address=_address(),
        recipient=_recipient(),
        items=_items(),
        order_status="shipped",
        shipped_at=SHIPPED_AT,
    )

    async with session_factory() as session:
        repo = SQLAlchemyDeliveryProjectionRepository(session)
        await repo.upsert(snapshot)
        await session.commit()

    async with session_factory() as session:
        repo = SQLAlchemyDeliveryProjectionRepository(session)
        loaded = await repo.get_for_update(order_id)

    assert loaded is not None
    assert loaded.order_id == order_id
    assert loaded.tenant_id == "tenant-1"
    assert loaded.address == snapshot.address
    assert loaded.recipient == snapshot.recipient
    assert loaded.items == snapshot.items
    assert loaded.order_status == "shipped"
    assert loaded.shipped_at == SHIPPED_AT
    assert loaded.is_complete


async def test_projection_upsert_never_nullifies_stored_fields(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Out-of-order events must not erase fields already stored."""
    order_id = OrderId(uuid4())

    async with session_factory() as session:
        repo = SQLAlchemyDeliveryProjectionRepository(session)
        await repo.upsert(
            OrderDeliverySnapshot(
                order_id=order_id,
                tenant_id="tenant-1",
                order_status="partially_shipped",
                shipped_at=SHIPPED_AT,
            )
        )
        await session.commit()

    # A later order-placed snapshot without a status.
    async with session_factory() as session:
        repo = SQLAlchemyDeliveryProjectionRepository(session)
        await repo.upsert(
            OrderDeliverySnapshot(
                order_id=order_id,
                tenant_id="tenant-1",
                address=_address(),
                recipient=_recipient(),
                items=_items(),
            )
        )
        await session.commit()

    async with session_factory() as session:
        repo = SQLAlchemyDeliveryProjectionRepository(session)
        loaded = await repo.get_for_update(order_id)

    assert loaded is not None
    # Placed data arrived...
    assert loaded.is_complete
    # ...and the earlier status was preserved.
    assert loaded.order_status == "partially_shipped"
    assert loaded.shipped_at == SHIPPED_AT


async def test_placed_then_shipped_creates_single_pending_delivery(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    order_id = uuid4()
    uow_factory = lambda: SQLAlchemyDeliveryUnitOfWork(session_factory)  # noqa: E731
    placed_handler = OrderPlacedProjectionHandler(uow_factory)
    shipped_handler = OrderShippedProjectionHandler(uow_factory)

    assert await placed_handler.handle(_placed(order_id)) is None

    created = await shipped_handler.handle(_shipped(order_id))
    assert created is not None

    # Replays create nothing new.
    assert await shipped_handler.handle(_shipped(order_id)) is None
    assert await placed_handler.handle(_placed(order_id)) is None

    async with session_factory() as session:
        rows = (await session.execute(select(DeliveryModel))).scalars().all()

    assert len(rows) == 1
    (row,) = rows
    assert row.id == created
    assert row.order_id == order_id
    assert row.status == DeliveryStatus.PENDING_ASSIGNMENT.value
    assert row.tenant_id == "tenant-1"
    assert row.courier_id is None
    assert row.address == _address().to_dict()
    assert row.recipient == _recipient().to_dict()
    assert len(row.items) == 2
    assert set(row.items[0]) == {"productId", "name", "quantity"}


async def test_shipped_before_placed_creates_delivery_on_placed(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    order_id = uuid4()
    uow_factory = lambda: SQLAlchemyDeliveryUnitOfWork(session_factory)  # noqa: E731
    placed_handler = OrderPlacedProjectionHandler(uow_factory)
    shipped_handler = OrderShippedProjectionHandler(uow_factory)

    assert await shipped_handler.handle(_shipped(order_id)) is None
    created = await placed_handler.handle(_placed(order_id))

    assert created is not None

    async with session_factory() as session:
        rows = (await session.execute(select(DeliveryModel))).scalars().all()

    assert len(rows) == 1
    assert rows[0].order_id == order_id


async def test_partially_shipped_does_not_create_delivery(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    order_id = uuid4()
    uow_factory = lambda: SQLAlchemyDeliveryUnitOfWork(session_factory)  # noqa: E731
    placed_handler = OrderPlacedProjectionHandler(uow_factory)
    shipped_handler = OrderShippedProjectionHandler(uow_factory)

    await placed_handler.handle(_placed(order_id))
    created = await shipped_handler.handle(
        _shipped(order_id, order_status="partially_shipped")
    )

    assert created is None

    async with session_factory() as session:
        rows = (await session.execute(select(DeliveryModel))).scalars().all()

    assert rows == []
