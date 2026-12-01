from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from modules.catalog.application.handlers import CreateProductHandler
from modules.catalog.infrastructure.models import ProductModel
from modules.catalog.infrastructure.unit_of_work import (
    SQLAlchemyProductUnitOfWork,
)
from modules.catalog.presentation.kafka_consumer import (
    CatalogCreateProductEnvelopeHandler,
)
from shared.kafka.envelope import EventEnvelope

pytestmark = pytest.mark.integration


async def test_envelope_persists_product(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seller = uuid4()
    envelope = EventEnvelope.new(
        type="catalog.commands.create-product",
        version=1,
        producer="test",
        payload={
            "sellerId": str(seller),
            "name": "Widget",
            "price": "100.00",
            "quantity": 5,
        },
        tenant_id="tenant-42",
    )

    handler = CreateProductHandler(
        lambda: SQLAlchemyProductUnitOfWork(session_factory)
    )
    envelope_handler = CatalogCreateProductEnvelopeHandler(handler)

    await envelope_handler(envelope)

    async with session_factory() as session:
        products = (
            await session.execute(select(ProductModel))
        ).scalars().all()

    assert len(products) == 1
    p = products[0]
    assert str(p.seller_id) == str(seller)
    assert p.name == "Widget"
    assert str(p.price_amount) == "100.00"
    assert p.price_currency == "RUB"
    assert p.quantity == 5
    assert p.tenant_id == "tenant-42"
