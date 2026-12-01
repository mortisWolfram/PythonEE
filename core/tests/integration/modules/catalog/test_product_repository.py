from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from modules.catalog.domain.entities import Product
from modules.catalog.domain.exceptions import ProductNotFoundError
from modules.catalog.domain.value_objects import (
    Money,
    ProductId,
    ProductName,
    SellerId,
)
from modules.catalog.infrastructure.models import ProductModel
from modules.catalog.infrastructure.repository import SQLAlchemyProductRepository

pytestmark = pytest.mark.integration


def _product() -> Product:
    return Product.create(
        seller_id=SellerId(uuid4()),
        name=ProductName("Widget"),
        price=Money.of("100.00"),
        quantity=5,
        tenant_id="tenant-1",
    )


async def test_add_then_get(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    product = _product()

    async with session_factory() as session:
        repo = SQLAlchemyProductRepository(session)
        await repo.add(product)
        await session.commit()

    async with session_factory() as session:
        repo = SQLAlchemyProductRepository(session)
        loaded = await repo.get(product.id)

    assert loaded is not None
    assert loaded.id == product.id
    assert loaded.seller_id == product.seller_id
    assert loaded.name.value == "Widget"
    assert loaded.price == Money.of("100.00")
    assert loaded.quantity == 5
    assert loaded.tenant_id == "tenant-1"


async def test_get_unknown_returns_none(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        repo = SQLAlchemyProductRepository(session)
        assert await repo.get(ProductId(uuid4())) is None


async def test_get_or_raise_unknown_raises(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        repo = SQLAlchemyProductRepository(session)
        with pytest.raises(ProductNotFoundError):
            await repo.get_or_raise(ProductId(uuid4()))


def _model(
    *,
    seller_id: UUID,
    name: str,
    created_at: datetime,
    tenant_id: str | None = None,
    quantity: int = 1,
    product_id: UUID | None = None,
) -> ProductModel:
    return ProductModel(
        id=product_id or uuid4(),
        seller_id=seller_id,
        tenant_id=tenant_id,
        name=name,
        price_amount=Decimal("10.00"),
        price_currency="RUB",
        quantity=quantity,
        created_at=created_at,
    )


async def test_list_page_orders_newest_first_and_paginates(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seller = uuid4()
    base = datetime(2026, 1, 1, tzinfo=UTC)
    async with session_factory() as session:
        for i in range(5):
            session.add(
                _model(
                    seller_id=seller,
                    name=f"Product-{i}",
                    created_at=base + timedelta(minutes=i),
                )
            )
        await session.commit()

    async with session_factory() as session:
        repo = SQLAlchemyProductRepository(session)
        first, total = await repo.list_page(page=1, page_size=2)
        last, _ = await repo.list_page(page=3, page_size=2)
        beyond, _ = await repo.list_page(page=4, page_size=2)

    assert total == 5
    assert [p.name.value for p in first] == ["Product-4", "Product-3"]
    assert [p.name.value for p in last] == ["Product-0"]
    assert beyond == []


async def test_list_page_filters_by_seller(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seller_a, seller_b = uuid4(), uuid4()
    base = datetime(2026, 1, 1, tzinfo=UTC)
    async with session_factory() as session:
        session.add_all(
            [
                _model(seller_id=seller_a, name="A-1", created_at=base),
                _model(seller_id=seller_a, name="A-2", created_at=base),
                _model(seller_id=seller_b, name="B-1", created_at=base),
            ]
        )
        await session.commit()

    async with session_factory() as session:
        repo = SQLAlchemyProductRepository(session)
        items, total = await repo.list_page(
            page=1, page_size=20, seller_id=SellerId(seller_a)
        )

    assert total == 2
    assert {p.name.value for p in items} == {"A-1", "A-2"}


async def test_list_page_filters_tenant_and_keeps_global_products(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seller = uuid4()
    base = datetime(2026, 1, 1, tzinfo=UTC)
    async with session_factory() as session:
        session.add_all(
            [
                _model(
                    seller_id=seller,
                    name="Tenant-1",
                    tenant_id="tenant-1",
                    created_at=base,
                ),
                _model(
                    seller_id=seller,
                    name="Tenant-2",
                    tenant_id="tenant-2",
                    created_at=base,
                ),
                _model(seller_id=seller, name="Global", created_at=base),
            ]
        )
        await session.commit()

    async with session_factory() as session:
        repo = SQLAlchemyProductRepository(session)
        items, total = await repo.list_page(
            page=1, page_size=20, tenant_id="tenant-1"
        )

    assert total == 2
    assert {p.name.value for p in items} == {"Tenant-1", "Global"}


async def test_get_many_returns_existing_products_only(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seller = uuid4()
    base = datetime(2026, 1, 1, tzinfo=UTC)
    first_id, second_id = uuid4(), uuid4()
    async with session_factory() as session:
        session.add_all(
            [
                _model(
                    seller_id=seller,
                    name="First",
                    created_at=base,
                    product_id=first_id,
                ),
                _model(
                    seller_id=seller,
                    name="Second",
                    created_at=base,
                    product_id=second_id,
                ),
            ]
        )
        await session.commit()

    missing_id = uuid4()
    async with session_factory() as session:
        repo = SQLAlchemyProductRepository(session)
        result = await repo.get_many(
            [ProductId(first_id), ProductId(missing_id), ProductId(second_id)]
        )

    assert {product.id.value for product in result} == {first_id, second_id}


async def test_get_many_filters_tenant_and_keeps_global_products(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seller = uuid4()
    base = datetime(2026, 1, 1, tzinfo=UTC)
    own_id, foreign_id, global_id = uuid4(), uuid4(), uuid4()
    async with session_factory() as session:
        session.add_all(
            [
                _model(
                    seller_id=seller,
                    name="Own",
                    tenant_id="tenant-1",
                    created_at=base,
                    product_id=own_id,
                ),
                _model(
                    seller_id=seller,
                    name="Foreign",
                    tenant_id="tenant-2",
                    created_at=base,
                    product_id=foreign_id,
                ),
                _model(
                    seller_id=seller,
                    name="Global",
                    created_at=base,
                    product_id=global_id,
                ),
            ]
        )
        await session.commit()

    async with session_factory() as session:
        repo = SQLAlchemyProductRepository(session)
        result = await repo.get_many(
            [ProductId(own_id), ProductId(foreign_id), ProductId(global_id)],
            tenant_id="tenant-1",
        )

    assert {product.id.value for product in result} == {own_id, global_id}


async def test_get_many_empty_ids_returns_empty(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with session_factory() as session:
        repo = SQLAlchemyProductRepository(session)
        assert await repo.get_many([], tenant_id="tenant-1") == []


async def test_list_page_search_is_case_insensitive_and_literal(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    seller = uuid4()
    base = datetime(2026, 1, 1, tzinfo=UTC)
    async with session_factory() as session:
        session.add_all(
            [
                _model(seller_id=seller, name="Widget", created_at=base),
                _model(seller_id=seller, name="WIDGET Pro", created_at=base),
                _model(seller_id=seller, name="100% Cotton", created_at=base),
                _model(seller_id=seller, name="under_score", created_at=base),
            ]
        )
        await session.commit()

    async with session_factory() as session:
        repo = SQLAlchemyProductRepository(session)
        widgets, widget_total = await repo.list_page(
            page=1, page_size=20, search="wid"
        )
        percent, percent_total = await repo.list_page(
            page=1, page_size=20, search="%"
        )
        underscore, underscore_total = await repo.list_page(
            page=1, page_size=20, search="_"
        )

    assert widget_total == 2
    assert {p.name.value for p in widgets} == {"Widget", "WIDGET Pro"}
    assert percent_total == 1
    assert percent[0].name.value == "100% Cotton"
    assert underscore_total == 1
    assert underscore[0].name.value == "under_score"
