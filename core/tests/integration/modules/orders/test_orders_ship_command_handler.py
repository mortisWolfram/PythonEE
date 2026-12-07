from __future__ import annotations

from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from modules.catalog.application.query_handlers import GetProductsByIdsHandler
from modules.catalog.infrastructure.models import ProductModel
from modules.catalog.infrastructure.unit_of_work import (
    SQLAlchemyProductUnitOfWork,
)
from modules.orders.application.handlers import CreateOrderHandler, ShipOrderHandler
from modules.orders.infrastructure.catalog_adapter import CatalogProductAdapter
from modules.orders.infrastructure.models import OrderModel
from modules.orders.infrastructure.unit_of_work import SQLAlchemyOrderUnitOfWork
from modules.orders.presentation.kafka_consumer import (
    OrdersCreateEnvelopeHandler,
    OrdersShipEnvelopeHandler,
)
from shared.kafka.envelope import EventEnvelope
from shared.outbox.model import OutboxMessage

pytestmark = pytest.mark.integration

TENANT_ID = "tenant-42"

DELIVERY_ADDRESS: dict[str, str] = {
    "country": "RU",
    "city": "Москва",
    "street": "Тверская",
    "building": "1",
    "postalCode": "101000",
}


def _create_envelope(
    *, order_id: UUID, seller_id: UUID, product_id: UUID
) -> EventEnvelope:
    payload: dict[str, Any] = {
        "orderId": str(order_id),
        "customerId": str(uuid4()),
        "items": [
            {
                "productId": str(product_id),
                "quantity": 1,
            }
        ],
        "deliveryAddress": dict(DELIVERY_ADDRESS),
        "recipient": {"name": "Иван Иванов", "phone": "+79990000000"},
    }
    return EventEnvelope.new(
        type="orders.commands.create",
        version=1,
        producer="test",
        payload=payload,
        tenant_id=TENANT_ID,
    )


async def _seed_order(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    order_id: UUID,
    seller_id: UUID,
    product_id: UUID,
) -> UUID:
    async with session_factory() as session:
        session.add(
            ProductModel(
                id=product_id,
                seller_id=seller_id,
                tenant_id=TENANT_ID,
                name="Widget",
                price_amount=Decimal("100.00"),
                price_currency="RUB",
                quantity=10,
            )
        )
        await session.commit()

    create_handler = CreateOrderHandler(
        lambda: SQLAlchemyOrderUnitOfWork(session_factory),
        CatalogProductAdapter(
            GetProductsByIdsHandler(
                lambda: SQLAlchemyProductUnitOfWork(session_factory)
            )
        ),
    )
    envelope = _create_envelope(
        order_id=order_id, seller_id=seller_id, product_id=product_id
    )
    await OrdersCreateEnvelopeHandler(create_handler)(envelope)

    async with session_factory() as session:
        order = (
            await session.execute(select(OrderModel))
        ).scalars().one()
        return order.id


async def test_ship_envelope_emits_order_shipped_outbox(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seller = uuid4()
    product = uuid4()
    order_id = await _seed_order(
        session_factory,
        order_id=uuid4(),
        seller_id=seller,
        product_id=product,
    )

    # Clear outbox of the create event so we can distinguish.
    async with session_factory() as session:
        msgs = (await session.execute(select(OutboxMessage))).scalars().all()
        for m in msgs:
            await session.delete(m)
        await session.commit()

    ship_envelope = EventEnvelope.new(
        type="orders.commands.ship",
        version=1,
        producer="test",
        payload={
            "orderId": str(order_id),
            "sellerId": str(seller),
        },
        tenant_id=TENANT_ID,
    )

    ship_handler = ShipOrderHandler(
        lambda: SQLAlchemyOrderUnitOfWork(session_factory)
    )
    await OrdersShipEnvelopeHandler(ship_handler)(ship_envelope)

    async with session_factory() as session:
        order = (
            await session.execute(select(OrderModel))
        ).scalars().one()
        outbox = (await session.execute(select(OutboxMessage))).scalars().all()

    assert order.status == "shipped"
    assert order.shipped_at is not None
    assert order.version == 2
    assert len(outbox) == 2

    by_type = {msg.event_type: msg for msg in outbox}
    shipped_msg = by_type["orders.events.order-shipped"]
    assert shipped_msg.topic == "orders.events.order-shipped.v1"
    assert shipped_msg.aggregate_id == str(order_id)
    assert shipped_msg.payload["causation_id"] == str(ship_envelope.message_id)
    assert shipped_msg.payload["payload"]["orderId"] == str(order_id)
    assert shipped_msg.payload["payload"]["sellerId"] == str(seller)
    assert shipped_msg.payload["payload"]["orderStatus"] == "shipped"

    changed_msg = by_type["orders.events.order-status-changed"]
    assert changed_msg.topic == "orders.events.order-status-changed.v1"
    assert changed_msg.payload["payload"]["fromStatus"] == "new"
    assert changed_msg.payload["payload"]["toStatus"] == "shipped"
    assert changed_msg.payload["payload"]["version"] == 2
