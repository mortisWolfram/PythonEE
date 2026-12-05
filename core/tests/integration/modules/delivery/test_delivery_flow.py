"""In-process delivery flow: order-placed → shipped → assign → delivered.

Everything runs against the real SQLAlchemy repositories and unit of work
through the application handlers. ``order-placed`` and ``order-shipped``
are fed as projection commands (what the Kafka adapters build); assignment
runs in its own transaction, exactly like the consumer does.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from modules.delivery.application.commands import (
    AssignCourier,
    MarkDelivered,
    ProjectOrderPlaced,
    ProjectOrderShipped,
)
from modules.delivery.application.handlers import (
    AssignCourierHandler,
    MarkDeliveredHandler,
    OrderPlacedProjectionHandler,
    OrderShippedProjectionHandler,
)
from modules.delivery.domain.value_objects import (
    Address,
    DeliveryItem,
    DeliveryStatus,
    Recipient,
)
from modules.delivery.infrastructure.courier_directory import (
    IdentityCourierDirectory,
)
from modules.delivery.infrastructure.models import DeliveryModel
from modules.delivery.infrastructure.unit_of_work import (
    SQLAlchemyDeliveryUnitOfWork,
)
from modules.identity.application.query_handlers import (
    ListActiveCouriersHandler,
)
from modules.identity.infrastructure.models import UserModel
from modules.identity.infrastructure.unit_of_work import (
    SQLAlchemyIdentityUnitOfWork,
)
from shared.outbox.model import OutboxMessage

pytestmark = pytest.mark.integration

TENANT_ID = "tenant-1"
FOREIGN_TENANT_ID = "tenant-2"
COURIER_A = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
COURIER_B = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
INACTIVE_COURIER = UUID("cccccccc-cccc-4ccc-8ccc-cccccccccccc")
FOREIGN_COURIER = UUID("dddddddd-dddd-4ddd-8ddd-dddddddddddd")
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


def _items() -> tuple[DeliveryItem, ...]:
    return (
        DeliveryItem(product_id=uuid4(), name="Widget", quantity=2),
        DeliveryItem(product_id=uuid4(), name="Gadget", quantity=1),
    )


async def _seed_user(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    user_id: UUID,
    role: str = "courier",
    is_active: bool = True,
    tenant_id: str | None = TENANT_ID,
) -> None:
    async with session_factory() as session:
        session.add(
            UserModel(
                id=user_id,
                email=f"{user_id}@example.com",
                role=role,
                capabilities=["delivery.delivery.read.own"],
                is_active=is_active,
                tenant_id=tenant_id,
                created_at=BASE,
            )
        )
        await session.commit()


class _Flow:
    """Handlers wired to the real UoW, mirroring the container layout."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        uow_factory = lambda: SQLAlchemyDeliveryUnitOfWork(session_factory)  # noqa: E731
        identity_uow_factory = (  # noqa: E731
            lambda: SQLAlchemyIdentityUnitOfWork(session_factory)
        )
        self.directory = IdentityCourierDirectory(
            ListActiveCouriersHandler(identity_uow_factory)
        )
        self.placed = OrderPlacedProjectionHandler(uow_factory)
        self.shipped = OrderShippedProjectionHandler(uow_factory)
        self.assign = AssignCourierHandler(uow_factory, self.directory)
        self.mark_delivered = MarkDeliveredHandler(uow_factory)


async def test_auto_assignment_and_completion_flow(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_user(session_factory, user_id=COURIER_B)
    await _seed_user(session_factory, user_id=COURIER_A)
    # Not eligible: inactive or another tenant.
    await _seed_user(session_factory, user_id=INACTIVE_COURIER, is_active=False)
    await _seed_user(
        session_factory, user_id=FOREIGN_COURIER, tenant_id=FOREIGN_TENANT_ID
    )

    flow = _Flow(session_factory)
    order_id = uuid4()

    assert (
        await flow.placed.handle(
            ProjectOrderPlaced(
                order_id=order_id,
                tenant_id=TENANT_ID,
                address=_address(),
                recipient=_recipient(),
                items=_items(),
            )
        )
        is None
    )
    delivery_id = await flow.shipped.handle(
        ProjectOrderShipped(
            order_id=order_id,
            tenant_id=TENANT_ID,
            order_status="shipped",
            shipped_at=SHIPPED_AT,
        )
    )
    assert delivery_id is not None

    # The consumer assigns in a separate transaction after projection commit.
    await flow.assign.handle(
        AssignCourier(
            delivery_id=delivery_id,
            message_id=uuid4(),
            correlation_id=uuid4(),
            tenant_id=TENANT_ID,
        )
    )

    async with session_factory() as session:
        delivery = (
            await session.execute(
                select(DeliveryModel).where(DeliveryModel.id == delivery_id)
            )
        ).scalar_one()

    # Least loaded, tie-broken by courierId as a string -> A.
    assert delivery.courier_id == COURIER_A
    assert delivery.status == DeliveryStatus.ASSIGNED.value
    assert delivery.assignment_mode == "auto"
    assert delivery.version == 2

    await flow.mark_delivered.handle(
        MarkDelivered(
            delivery_id=delivery_id,
            courier_id=COURIER_A,
            message_id=uuid4(),
            correlation_id=uuid4(),
            tenant_id=TENANT_ID,
        )
    )

    async with session_factory() as session:
        delivery = (
            await session.execute(
                select(DeliveryModel).where(DeliveryModel.id == delivery_id)
            )
        ).scalar_one()
        outbox = (
            (
                await session.execute(
                    select(OutboxMessage).order_by(OutboxMessage.created_at)
                )
            )
            .scalars()
            .all()
        )

    assert delivery.status == DeliveryStatus.DELIVERED.value
    assert delivery.delivered_at is not None
    assert delivery.version == 3

    assert [message.topic for message in outbox] == [
        "delivery.events.delivery-assigned.v1",
        "delivery.events.delivery-completed.v1",
    ]
    assigned_payload = outbox[0].payload
    completed_payload = outbox[1].payload

    assert assigned_payload["producer"] == "core.delivery"
    assert assigned_payload["type"] == "delivery.events.delivery-assigned"
    assert assigned_payload["tenant_id"] == TENANT_ID
    assert assigned_payload["payload"]["deliveryId"] == str(delivery_id)
    assert assigned_payload["payload"]["courierId"] == str(COURIER_A)

    assert completed_payload["type"] == "delivery.events.delivery-completed"
    assert completed_payload["causation_id"] is not None
    assert completed_payload["payload"]["deliveryId"] == str(delivery_id)
    assert completed_payload["payload"]["orderId"] == str(order_id)
    assert completed_payload["payload"]["courierId"] == str(COURIER_A)


async def test_manual_assignment_records_actor_and_mode(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_user(session_factory, user_id=COURIER_A)
    await _seed_user(session_factory, user_id=COURIER_B)

    flow = _Flow(session_factory)
    order_id = uuid4()
    await flow.placed.handle(
        ProjectOrderPlaced(
            order_id=order_id,
            tenant_id=TENANT_ID,
            address=_address(),
            recipient=_recipient(),
            items=_items(),
        )
    )
    delivery_id = await flow.shipped.handle(
        ProjectOrderShipped(
            order_id=order_id,
            tenant_id=TENANT_ID,
            order_status="shipped",
            shipped_at=SHIPPED_AT,
        )
    )
    assert delivery_id is not None

    actor = uuid4()
    await flow.assign.handle(
        AssignCourier(
            delivery_id=delivery_id,
            courier_id=COURIER_B,
            actor_id=actor,
            message_id=uuid4(),
            correlation_id=uuid4(),
            tenant_id=TENANT_ID,
        )
    )

    async with session_factory() as session:
        delivery = (
            await session.execute(
                select(DeliveryModel).where(DeliveryModel.id == delivery_id)
            )
        ).scalar_one()

    assert delivery.courier_id == COURIER_B
    assert delivery.assignment_mode == "manual"
    assert delivery.assigned_by == actor


async def test_no_active_courier_leaves_delivery_pending(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    only_inactive = UUID("eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee")
    await _seed_user(session_factory, user_id=only_inactive, is_active=False)

    flow = _Flow(session_factory)
    order_id = uuid4()
    await flow.placed.handle(
        ProjectOrderPlaced(
            order_id=order_id,
            tenant_id=TENANT_ID,
            address=_address(),
            recipient=_recipient(),
            items=_items(),
        )
    )
    delivery_id = await flow.shipped.handle(
        ProjectOrderShipped(
            order_id=order_id,
            tenant_id=TENANT_ID,
            order_status="shipped",
            shipped_at=SHIPPED_AT,
        )
    )
    assert delivery_id is not None

    await flow.assign.handle(
        AssignCourier(
            delivery_id=delivery_id,
            message_id=uuid4(),
            correlation_id=uuid4(),
            tenant_id=TENANT_ID,
        )
    )

    async with session_factory() as session:
        delivery = (
            await session.execute(
                select(DeliveryModel).where(DeliveryModel.id == delivery_id)
            )
        ).scalar_one()
        outbox = (await session.execute(select(OutboxMessage))).scalars().all()

    assert delivery.status == DeliveryStatus.PENDING_ASSIGNMENT.value
    assert delivery.courier_id is None
    assert outbox == []


async def test_courier_directory_lists_active_couriers_by_id(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_user(session_factory, user_id=COURIER_B)
    await _seed_user(session_factory, user_id=COURIER_A)
    await _seed_user(session_factory, user_id=INACTIVE_COURIER, is_active=False)
    await _seed_user(session_factory, user_id=uuid4(), role="seller")
    await _seed_user(
        session_factory, user_id=FOREIGN_COURIER, tenant_id=FOREIGN_TENANT_ID
    )

    directory = IdentityCourierDirectory(
        ListActiveCouriersHandler(
            lambda: SQLAlchemyIdentityUnitOfWork(session_factory)
        )
    )

    active = await directory.list_active(TENANT_ID)

    assert [courier.id for courier in active] == [COURIER_A, COURIER_B]
    assert all(courier.tenant_id == TENANT_ID for courier in active)
    assert await directory.get_active(COURIER_A, TENANT_ID) is not None
    assert await directory.get_active(INACTIVE_COURIER, TENANT_ID) is None
    assert await directory.get_active(FOREIGN_COURIER, TENANT_ID) is None
