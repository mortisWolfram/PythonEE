from __future__ import annotations

from uuid import UUID

import pytest

from modules.catalog.application.queries import GetProduct, ListProducts, ProductPage
from modules.catalog.application.query_handlers import (
    GetProductHandler,
    ListProductsHandler,
)
from modules.catalog.domain.entities import Product
from modules.catalog.domain.exceptions import ProductNotFoundError
from modules.catalog.domain.value_objects import (
    Money,
    ProductId,
    ProductName,
    SellerId,
)

SELLER_ID = UUID("5f5f5f5f-5f5f-4f5f-8f5f-5f5f5f5f5f5f")
PRODUCT_ID = UUID("4f4f4f4f-4f4f-4f4f-8f4f-4f4f4f4f4f4f")


def _product(*, tenant_id: str | None = None) -> Product:
    return Product(
        id=ProductId(PRODUCT_ID),
        seller_id=SellerId(SELLER_ID),
        name=ProductName("Widget"),
        price=Money.of("100.00"),
        quantity=10,
        tenant_id=tenant_id,
    )


class FakeProductRepository:
    def __init__(self, products: list[Product], *, total: int | None = None) -> None:
        self.products = products
        self.total = len(products) if total is None else total
        self.list_calls: list[dict[str, object]] = []
        self.get_calls: list[ProductId] = []

    async def list_page(self, **kwargs: object) -> tuple[list[Product], int]:
        self.list_calls.append(kwargs)
        return self.products, self.total

    async def get(self, id: ProductId) -> Product | None:
        self.get_calls.append(id)
        return next((p for p in self.products if p.id == id), None)


class FakeProductUnitOfWork:
    def __init__(self, repository: FakeProductRepository) -> None:
        self.products = repository

    async def __aenter__(self) -> FakeProductUnitOfWork:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None


async def test_list_products_forwards_filters_and_returns_page() -> None:
    product = _product()
    repository = FakeProductRepository([product], total=42)
    handler = ListProductsHandler(lambda: FakeProductUnitOfWork(repository))

    page = await handler.handle(
        ListProducts(
            page=2,
            page_size=5,
            seller_id=SELLER_ID,
            tenant_id="tenant-1",
            search="wid",
        )
    )

    assert page == ProductPage(items=[product], page=2, page_size=5, total=42)
    assert repository.list_calls == [
        {
            "page": 2,
            "page_size": 5,
            "seller_id": SellerId(SELLER_ID),
            "tenant_id": "tenant-1",
            "search": "wid",
        }
    ]


async def test_get_product_returns_visible_product() -> None:
    product = _product(tenant_id="tenant-1")
    repository = FakeProductRepository([product])
    handler = GetProductHandler(lambda: FakeProductUnitOfWork(repository))

    result = await handler.handle(
        GetProduct(product_id=PRODUCT_ID, tenant_id="tenant-1")
    )

    assert result is product
    assert repository.get_calls == [ProductId(PRODUCT_ID)]


async def test_get_product_raises_when_missing() -> None:
    repository = FakeProductRepository([])
    handler = GetProductHandler(lambda: FakeProductUnitOfWork(repository))

    with pytest.raises(ProductNotFoundError):
        await handler.handle(GetProduct(product_id=PRODUCT_ID))


async def test_get_product_hides_other_tenant_product() -> None:
    repository = FakeProductRepository([_product(tenant_id="tenant-2")])
    handler = GetProductHandler(lambda: FakeProductUnitOfWork(repository))

    with pytest.raises(ProductNotFoundError):
        await handler.handle(GetProduct(product_id=PRODUCT_ID, tenant_id="tenant-1"))


async def test_get_product_allows_global_product_for_any_tenant() -> None:
    product = _product(tenant_id=None)
    repository = FakeProductRepository([product])
    handler = GetProductHandler(lambda: FakeProductUnitOfWork(repository))

    result = await handler.handle(
        GetProduct(product_id=PRODUCT_ID, tenant_id="tenant-1")
    )

    assert result is product
