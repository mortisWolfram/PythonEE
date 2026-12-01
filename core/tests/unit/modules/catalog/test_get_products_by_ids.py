from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID, uuid4

from modules.catalog.application.queries import GetProductsByIds
from modules.catalog.application.query_handlers import GetProductsByIdsHandler
from modules.catalog.domain.entities import Product
from modules.catalog.domain.value_objects import (
    Money,
    ProductId,
    ProductName,
    SellerId,
)
from modules.catalog.infrastructure.repository import SQLAlchemyProductRepository

SELLER_ID = UUID("5f5f5f5f-5f5f-4f5f-8f5f-5f5f5f5f5f5f")


def _product(
    product_id: UUID | None = None,
    *,
    tenant_id: str | None = None,
) -> Product:
    return Product(
        id=ProductId(product_id or uuid4()),
        seller_id=SellerId(SELLER_ID),
        name=ProductName("Widget"),
        price=Money.of("100.00"),
        quantity=10,
        tenant_id=tenant_id,
    )


class _FakeProductRepository:
    """In-memory repository mirroring ``get_many`` tenant semantics."""

    def __init__(self, products: Sequence[Product]) -> None:
        self._products = list(products)
        self.calls: list[tuple[tuple[ProductId, ...], str | None]] = []

    async def get_many(
        self,
        ids: Sequence[ProductId],
        tenant_id: str | None = None,
    ) -> list[Product]:
        self.calls.append((tuple(ids), tenant_id))
        wanted = {product_id.value for product_id in ids}
        return [
            product
            for product in self._products
            if product.id.value in wanted
            and (tenant_id is None or product.tenant_id in (None, tenant_id))
        ]


class _FakeProductUnitOfWork:
    def __init__(self, repository: _FakeProductRepository) -> None:
        self.products = repository

    async def __aenter__(self) -> _FakeProductUnitOfWork:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None


class _NoQuerySession:
    """Session stub that fails if the repository issues a statement."""

    async def execute(self, *_args: object, **_kwargs: object) -> object:
        raise AssertionError("get_many([]) must not hit the database")


async def test_empty_ids_return_empty_without_query() -> None:
    repository = SQLAlchemyProductRepository(_NoQuerySession())  # type: ignore[arg-type]

    result = await repository.get_many([], tenant_id="tenant-1")

    assert result == []


async def test_handler_drops_missing_ids() -> None:
    first = _product("11111111-1111-4111-8111-111111111111")
    third = _product("33333333-3333-4333-8333-333333333333")
    missing = uuid4()
    repository = _FakeProductRepository([first, third])
    handler = GetProductsByIdsHandler(
        lambda: _FakeProductUnitOfWork(repository)  # type: ignore[arg-type]
    )

    result = await handler.handle(
        GetProductsByIds(
            product_ids=(first.id.value, missing, third.id.value),
        )
    )

    assert {product.id.value for product in result} == {
        first.id.value,
        third.id.value,
    }
    assert repository.calls == [
        (
            (first.id, ProductId(missing), third.id),
            None,
        )
    ]


async def test_handler_returns_only_tenant_and_global_products() -> None:
    own = _product("11111111-1111-4111-8111-111111111111", tenant_id="tenant-1")
    foreign = _product("22222222-2222-4222-8222-222222222222", tenant_id="tenant-2")
    global_product = _product("33333333-3333-4333-8333-333333333333", tenant_id=None)
    repository = _FakeProductRepository([own, foreign, global_product])
    handler = GetProductsByIdsHandler(
        lambda: _FakeProductUnitOfWork(repository)  # type: ignore[arg-type]
    )

    result = await handler.handle(
        GetProductsByIds(
            product_ids=(
                own.id.value,
                foreign.id.value,
                global_product.id.value,
            ),
            tenant_id="tenant-1",
        )
    )

    assert {product.id.value for product in result} == {
        own.id.value,
        global_product.id.value,
    }
    assert repository.calls[0][1] == "tenant-1"


async def test_handler_returns_everything_when_tenant_is_not_set() -> None:
    first = _product("11111111-1111-4111-8111-111111111111", tenant_id="tenant-1")
    second = _product("22222222-2222-4222-8222-222222222222", tenant_id="tenant-2")
    repository = _FakeProductRepository([first, second])
    handler = GetProductsByIdsHandler(
        lambda: _FakeProductUnitOfWork(repository)  # type: ignore[arg-type]
    )

    result = await handler.handle(
        GetProductsByIds(product_ids=(first.id.value, second.id.value))
    )

    assert {product.id.value for product in result} == {
        first.id.value,
        second.id.value,
    }
