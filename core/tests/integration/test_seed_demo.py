from __future__ import annotations

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from modules.catalog.infrastructure.models import ProductModel
from modules.identity.infrastructure.models import UserModel
from shared.demo.seed import (
    COURIER_ID,
    CUSTOMER_ID,
    DEMO_PRODUCTS,
    DEMO_USERS,
    SELLER_ID,
    seed,
)

pytestmark = pytest.mark.integration


async def test_seed_creates_demo_users_and_products(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    report = await seed(session_factory)

    assert len(report.created_users) == len(DEMO_USERS)
    assert len(report.created_products) == len(DEMO_PRODUCTS)

    async with session_factory() as session:
        users = (await session.execute(select(UserModel))).scalars().all()
        products = (await session.execute(select(ProductModel))).scalars().all()

    assert {str(user.id) for user in users} == {
        str(CUSTOMER_ID),
        str(SELLER_ID),
        str(COURIER_ID),
    }
    assert {product.name for product in products} == {
        product.name for product in DEMO_PRODUCTS
    }
    assert {product.seller_id for product in products} == {SELLER_ID}


async def test_seed_is_idempotent(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await seed(session_factory)
    second = await seed(session_factory)

    assert second.created_users == []
    assert second.created_products == []

    async with session_factory() as session:
        user_count = (
            await session.execute(select(func.count()).select_from(UserModel))
        ).scalar_one()
        product_count = (
            await session.execute(select(func.count()).select_from(ProductModel))
        ).scalar_one()

    assert user_count == len(DEMO_USERS)
    assert product_count == len(DEMO_PRODUCTS)
