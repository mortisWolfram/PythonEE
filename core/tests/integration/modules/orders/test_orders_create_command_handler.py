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
from modules.orders.application.exceptions import ProductNotFoundError
from modules.orders.application.handlers import CreateOrderHandler
from modules.orders.infrastructure.catalog_adapter import CatalogProductAdapter
from modules.orders.infrastructure.models import OrderModel
from modules.orders.infrastructure.unit_of_work import SQLAlchemyOrderUnitOfWork
from modules.orders.presentation.kafka_consumer import OrdersCreateEnvelopeHandler
from shared.kafka.envelope import EventEnvelope
from shared.outbox.model import OutboxMessage

pytestmark = pytest.mark.integration

TENANT_ID = "tenant-42"

DELIVERY_ADDRESS: dict[str, str] = {
    "country": "RU",
    "city": "Москва",
    "street": "Тверская",
    "building": "1",
    "apartment": "10",
    "postalCode": "101000",
}
RECIPIENT: dict[str, str] = {
    "name": "Иван Иванов",
    "phone": "+79990000000",
}


def _payload(
    *,
    order_id: UUID,
    customer_id: UUID,
    product_id: UUID,
    quantity: int = 2,
    comment: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "orderId": str(order_id),
        "customerId": str(customer_id),
        "items": [
            {
                "productId": str(product_id),
                "quantity": quantity,
            }
        ],
        "deliveryAddress": dict(DELIVERY_ADDRESS),
        "recipient": dict(RECIPIENT),
    }
    if comment is not None:
        payload["comment"] = comment
    return payload


def _envelope(payload: dict[str, Any]) -> EventEnvelope:
    return EventEnvelope.new(
        type="orders.commands.create",
        version=1,
        producer="test",
        payload=payload,
        tenant_id=TENANT_ID,
    )


def _handler(
    session_factory: async_sessionmaker[AsyncSession],
) -> OrdersCreateEnvelopeHandler:
    return OrdersCreateEnvelopeHandler(
        CreateOrderHandler(
            lambda: SQLAlchemyOrderUnitOfWork(session_factory),
            CatalogProductAdapter(
                GetProductsByIdsHandler(
                    lambda: SQLAlchemyProductUnitOfWork(session_factory)
                )
            ),
        )
    )


async def _seed_product(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    product_id: UUID,
    seller_id: UUID,
    tenant_id: str = TENANT_ID,
    name: str = "Widget",
    price: str = "100.00",
    currency: str = "RUB",
    quantity: int = 10,
) -> None:
    async with session_factory() as session:
        session.add(
            ProductModel(
                id=product_id,
                seller_id=seller_id,
                tenant_id=tenant_id,
                name=name,
                price_amount=Decimal(price),
                price_currency=currency,
                quantity=quantity,
            )
        )
        await session.commit()


async def test_envelope_persists_order_and_outbox(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    customer = uuid4()
    product = uuid4()
    seller = uuid4()
    order_id = uuid4()
    await _seed_product(
        session_factory, product_id=product, seller_id=seller
    )

    envelope = _envelope(
        _payload(
            order_id=order_id,
            customer_id=customer,
            product_id=product,
            comment="Позвонить за час",
        )
    )

    await _handler(session_factory)(envelope)

    async with session_factory() as session:
        orders = (await session.execute(select(OrderModel))).scalars().all()
        outbox = (await session.execute(select(OutboxMessage))).scalars().all()

    assert len(orders) == 1
    assert len(outbox) == 1

    order = orders[0]
    msg = outbox[0]

    assert order.id == order_id
    assert order.customer_id == customer
    assert order.tenant_id == TENANT_ID
    assert str(order.total_amount) == "200.00"
    assert order.total_currency == "RUB"
    assert order.delivery_address == DELIVERY_ADDRESS
    assert order.recipient == RECIPIENT
    assert order.comment == "Позвонить за час"

    assert msg.event_type == "orders.events.order-placed"
    assert msg.topic == "orders.events.order-placed.v1"
    assert msg.aggregate_id == str(order_id)
    assert msg.payload["causation_id"] == str(envelope.message_id)
    assert msg.payload["correlation_id"] == str(envelope.correlation_id)
    assert msg.payload["tenant_id"] == TENANT_ID
    assert msg.payload["producer"] == "core.orders"

    body = msg.payload["payload"]
    assert body["orderId"] == str(order_id)
    assert body["customerId"] == str(customer)
    assert body["totalAmount"] == {"amount": "200.00", "currency": "RUB"}
    assert body["deliveryAddress"] == DELIVERY_ADDRESS
    assert body["recipient"] == RECIPIENT
    assert body["comment"] == "Позвонить за час"
    assert body["items"] == [
        {
            "productId": str(product),
            "sellerId": str(seller),
            "name": "Widget",
            "quantity": 2,
            "unitPrice": {"amount": "100.00", "currency": "RUB"},
        }
    ]


async def test_duplicate_order_id_is_idempotent(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    customer = uuid4()
    product = uuid4()
    order_id = uuid4()
    await _seed_product(
        session_factory, product_id=product, seller_id=uuid4()
    )

    envelope = _envelope(
        _payload(
            order_id=order_id,
            customer_id=customer,
            product_id=product,
        )
    )
    handler = _handler(session_factory)

    await handler(envelope)
    await handler(envelope)

    async with session_factory() as session:
        orders = (await session.execute(select(OrderModel))).scalars().all()
        outbox = (await session.execute(select(OutboxMessage))).scalars().all()

    assert len(orders) == 1
    assert len(outbox) == 1
    assert orders[0].id == order_id


async def test_unknown_product_is_rejected_without_creating_order(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    envelope = _envelope(
        _payload(
            order_id=uuid4(),
            customer_id=uuid4(),
            product_id=uuid4(),
        )
    )

    with pytest.raises(ProductNotFoundError):
        await _handler(session_factory)(envelope)

    async with session_factory() as session:
        orders = (await session.execute(select(OrderModel))).scalars().all()
        outbox = (await session.execute(select(OutboxMessage))).scalars().all()

    assert orders == []
    assert outbox == []
