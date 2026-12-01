from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from modules.catalog.domain.entities import Product
from modules.catalog.domain.value_objects import (
    Money,
    ProductId,
    ProductName,
    SellerId,
)
from modules.catalog.infrastructure.unit_of_work import (
    SQLAlchemyProductUnitOfWork,
)
from modules.identity.domain.entities import User
from modules.identity.domain.value_objects import (
    Capabilities,
    Email,
    Role,
    UserId,
)
from modules.identity.infrastructure.unit_of_work import (
    SQLAlchemyIdentityUnitOfWork,
)

# Stable UUIDs make the demo reproducible: the same ids can be pasted into
# ``X-User-Id`` headers and catalog requests.
SELLER_ID = UUID("11111111-1111-4111-8111-111111111111")
CUSTOMER_ID = UUID("22222222-2222-4222-8222-222222222222")
COURIER_ID = UUID("33333333-3333-4333-8333-333333333333")

PRODUCT_IDS = (
    UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa01"),
    UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa02"),
    UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa03"),
)


@dataclass(frozen=True)
class DemoUser:
    id: UUID
    email: str
    role: Role
    capabilities: frozenset[str]


@dataclass(frozen=True)
class DemoProduct:
    id: UUID
    name: str
    price: str
    quantity: int


DEMO_USERS: tuple[DemoUser, ...] = (
    DemoUser(
        id=SELLER_ID,
        email="seller@example.com",
        role=Role.SELLER,
        capabilities=frozenset(
            {
                "catalog.product.write",
                "orders.order.read.own",
                "orders.order.ship.own",
            }
        ),
    ),
    DemoUser(
        id=CUSTOMER_ID,
        email="customer@example.com",
        role=Role.CUSTOMER,
        capabilities=frozenset(
            {
                "catalog.product.read",
                "orders.order.create",
                "orders.order.read.own",
            }
        ),
    ),
    DemoUser(
        id=COURIER_ID,
        email="courier@example.com",
        role=Role.COURIER,
        capabilities=frozenset(
            {
                "delivery.delivery.read.own",
                "delivery.delivery.complete.own",
            }
        ),
    ),
)

DEMO_PRODUCTS: tuple[DemoProduct, ...] = (
    DemoProduct(
        id=PRODUCT_IDS[0],
        name="Widget",
        price="100.00",
        quantity=10,
    ),
    DemoProduct(
        id=PRODUCT_IDS[1],
        name="Gadget",
        price="250.50",
        quantity=5,
    ),
    DemoProduct(
        id=PRODUCT_IDS[2],
        name="Doohickey",
        price="49.99",
        quantity=7,
    ),
)


@dataclass(frozen=True)
class SeedReport:
    """What was actually inserted; empty lists on a repeated run."""

    created_users: list[str]
    created_products: list[str]


async def seed(
    session_factory: async_sessionmaker[AsyncSession],
) -> SeedReport:
    """Insert demo users/products; safe to run repeatedly."""
    created_users: list[str] = []
    async with SQLAlchemyIdentityUnitOfWork(session_factory) as uow:
        for demo in DEMO_USERS:
            existing_user = await uow.users.get(UserId(demo.id))
            if existing_user is None:
                existing_user = await uow.users.find_by_email(Email(demo.email))
            if existing_user is not None:
                continue
            await uow.users.add(
                User(
                    id=UserId(demo.id),
                    email=Email(demo.email),
                    role=demo.role,
                    capabilities=Capabilities(demo.capabilities),
                )
            )
            created_users.append(demo.email)
        await uow.commit()

    created_products: list[str] = []
    async with SQLAlchemyProductUnitOfWork(session_factory) as uow:
        for product_demo  in DEMO_PRODUCTS:
            existing_product = await uow.products.get(ProductId(product_demo .id))
            if existing_product is not None:
                continue
            await uow.products.add(
                Product(
                    id=ProductId(product_demo .id),
                    seller_id=SellerId(SELLER_ID),
                    name=ProductName(product_demo .name),
                    price=Money.of(product_demo .price),
                    quantity=product_demo .quantity,
                )
            )
            created_products.append(product_demo .name)
        await uow.commit()

    return SeedReport(
        created_users=created_users,
        created_products=created_products,
    )


async def seed_from_url(database_url: str) -> SeedReport:
    engine = create_async_engine(database_url, pool_pre_ping=True)
    try:
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        return await seed(session_factory)
    finally:
        await engine.dispose()
