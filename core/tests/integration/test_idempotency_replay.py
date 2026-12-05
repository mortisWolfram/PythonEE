"""Idempotency at two layers, against a real Postgres (T4).

``KafkaConsumer`` deduplicates on ``messageId`` via ``PostgresIdempotencyStore``
(``shared/idempotency``), while ``CreateOrderHandler`` deduplicates on
``orderId``. This test drives the real consumer wrapper + the real handler +
the real store:

1. the same command with the **same ``messageId``** is processed once — the
   handler is not invoked a second time;
2. the same command with the **same ``orderId`` but a new ``messageId``**
   reaches the handler, yet produces no second order and no second
   ``order-placed`` outbox message.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from modules.catalog.application.query_handlers import GetProductsByIdsHandler
from modules.catalog.infrastructure.models import ProductModel
from modules.catalog.infrastructure.unit_of_work import SQLAlchemyProductUnitOfWork
from modules.orders.application.handlers import CreateOrderHandler
from modules.orders.infrastructure.catalog_adapter import CatalogProductAdapter
from modules.orders.infrastructure.models import OrderModel
from modules.orders.infrastructure.unit_of_work import SQLAlchemyOrderUnitOfWork
from modules.orders.presentation.kafka_consumer import OrdersCreateEnvelopeHandler
from shared.idempotency.postgres import PostgresIdempotencyStore
from shared.kafka.consumer import KafkaConsumer
from shared.kafka.envelope import EventEnvelope
from shared.kafka.serializer import JsonSerializer
from shared.outbox.model import OutboxMessage

pytestmark = pytest.mark.integration

TENANT_ID = "tenant-77"

DELIVERY_ADDRESS: dict[str, str] = {
    "country": "RU",
    "city": "Москва",
    "street": "Тверская",
    "building": "1",
    "postalCode": "101000",
}
RECIPIENT: dict[str, str] = {"name": "Иван Иванов", "phone": "+79990000000"}


@dataclass
class _Record:
    topic: str
    key: bytes | None
    value: bytes


class _FakeConsumer:
    def __init__(self) -> None:
        self.commits = 0

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None

    async def getone(self) -> _Record:
        raise NotImplementedError

    async def commit(self) -> None:
        self.commits += 1


async def _seed_product(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    product_id: UUID,
    seller_id: UUID,
) -> None:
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


def _payload(*, order_id: UUID, customer_id: UUID, product_id: UUID) -> dict[str, Any]:
    return {
        "orderId": str(order_id),
        "customerId": str(customer_id),
        "items": [{"productId": str(product_id), "quantity": 2}],
        "deliveryAddress": dict(DELIVERY_ADDRESS),
        "recipient": dict(RECIPIENT),
    }


def _record(payload: dict[str, Any], *, key: UUID) -> tuple[_Record, EventEnvelope]:
    envelope = EventEnvelope.new(
        type="orders.commands.create",
        version=1,
        producer="test",
        payload=payload,
        tenant_id=TENANT_ID,
    )
    record = _Record(
        topic="orders.commands.create.v1",
        key=str(key).encode(),
        value=JsonSerializer().serialize(envelope),
    )
    return record, envelope


async def _counts(session_factory: async_sessionmaker[AsyncSession]) -> tuple[int, int]:
    async with session_factory() as session:
        orders = (
            await session.execute(select(func.count()).select_from(OrderModel))
        ).scalar_one()
        outbox = (
            await session.execute(select(func.count()).select_from(OutboxMessage))
        ).scalar_one()
    return int(orders), int(outbox)


async def test_replayed_message_id_runs_the_handler_once(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    product_id, seller_id = uuid4(), uuid4()
    order_id, customer_id = uuid4(), uuid4()
    await _seed_product(
        session_factory, product_id=product_id, seller_id=seller_id
    )

    inner = _handler(session_factory)
    calls: list[EventEnvelope] = []

    async def handler(envelope: EventEnvelope) -> None:
        calls.append(envelope)
        await inner(envelope)

    store = PostgresIdempotencyStore(session_factory)
    fake = _FakeConsumer()
    consumer = KafkaConsumer(
        consumer=fake,
        serializer=JsonSerializer(),
        idempotency=store,
        handler=handler,
        getone_timeout_s=0.01,
        error_backoff_s=0.0,
    )

    record, envelope = _record(
        _payload(order_id=order_id, customer_id=customer_id, product_id=product_id),
        key=order_id,
    )

    await consumer._process_one(record)
    await consumer._process_one(record)  # identical bytes, identical messageId

    assert len(calls) == 1, "handler must not run twice for one messageId"
    assert fake.commits == 2  # the duplicate is skipped, offset still committed
    assert await store.is_processed(envelope.message_id) is True
    assert await _counts(session_factory) == (1, 1)

    # ...and a *different* messageId for the same orderId reaches the handler
    # but cannot create a second order or a second event.
    record2, _ = _record(
        _payload(order_id=order_id, customer_id=customer_id, product_id=product_id),
        key=order_id,
    )
    await consumer._process_one(record2)

    assert len(calls) == 2, "a new messageId is not deduplicated by the store"
    assert await _counts(session_factory) == (1, 1), "orderId dedup must hold"


async def test_processed_message_id_is_recorded_once(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    store = PostgresIdempotencyStore(session_factory)
    message_id = uuid4()

    assert await store.is_processed(message_id) is False
    await store.mark_processed(message_id)
    await store.mark_processed(message_id)  # no duplicate row, no error

    assert await store.is_processed(message_id) is True
