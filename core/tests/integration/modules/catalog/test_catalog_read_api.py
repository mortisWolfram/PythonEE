from __future__ import annotations

from collections.abc import AsyncIterator
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from modules.catalog.application.query_handlers import (
    GetProductHandler,
    ListProductsHandler,
)
from modules.catalog.domain.entities import Product
from modules.catalog.domain.value_objects import (
    Money,
    ProductName,
    SellerId,
)
from modules.catalog.infrastructure.repository import SQLAlchemyProductRepository
from modules.catalog.infrastructure.unit_of_work import (
    SQLAlchemyProductUnitOfWork,
)
from modules.catalog.presentation.http import router as catalog_router
from shared.http.errors import install_error_handlers

pytestmark = pytest.mark.integration

CUSTOMER_ID = UUID("22222222-2222-4222-8222-222222222222")
SELLER_ID = UUID("5f5f5f5f-5f5f-4f5f-8f5f-5f5f5f5f5f5f")


def _headers(
    *,
    role: str = "customer",
    user_id: UUID | None = None,
    tenant_id: str | None = None,
) -> dict[str, str]:
    headers = {
        "X-User-Id": str(user_id or CUSTOMER_ID),
        "X-User-Role": role,
    }
    if tenant_id is not None:
        headers["X-Tenant-Id"] = tenant_id
    return headers


@pytest.fixture
def catalog_app(
    session_factory: async_sessionmaker[AsyncSession],
) -> FastAPI:
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(catalog_router)
    uow_factory = lambda: SQLAlchemyProductUnitOfWork(session_factory)  # noqa: E731
    app.state.container = SimpleNamespace(
        list_products=ListProductsHandler(uow_factory),
        get_product=GetProductHandler(uow_factory),
    )
    return app


@pytest.fixture
async def client(catalog_app: FastAPI) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=catalog_app)
    async with AsyncClient(transport=transport, base_url="http://core") as c:
        yield c


async def _add_product(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    seller_id: UUID = SELLER_ID,
    name: str = "Widget",
    price: str = "100.00",
    quantity: int = 10,
    tenant_id: str | None = None,
) -> Product:
    product = Product.create(
        seller_id=SellerId(seller_id),
        name=ProductName(name),
        price=Money.of(price),
        quantity=quantity,
        tenant_id=tenant_id,
    )
    async with session_factory() as session:
        await SQLAlchemyProductRepository(session).add(product)
        await session.commit()
    return product


async def test_list_products_returns_camel_case_page(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    product = await _add_product(session_factory)

    response = await client.get(
        "/api/v1/catalog/products",
        headers=_headers(),
        params={"page": 1, "pageSize": 20},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["page"] == 1
    assert body["pageSize"] == 20
    assert body["total"] == 1
    assert body["items"] == [
        {
            "productId": str(product.id.value),
            "sellerId": str(SELLER_ID),
            "name": "Widget",
            "price": {"amount": "100.00", "currency": "RUB"},
            "availableQuantity": 10,
        }
    ]


async def test_list_products_filters_by_seller_and_search(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    other_seller = uuid4()
    await _add_product(session_factory, name="Widget")
    await _add_product(session_factory, name="Gadget")
    await _add_product(session_factory, seller_id=other_seller, name="Widget Pro")

    by_seller = await client.get(
        "/api/v1/catalog/products",
        headers=_headers(),
        params={"sellerId": str(SELLER_ID)},
    )
    by_search = await client.get(
        "/api/v1/catalog/products",
        headers=_headers(),
        params={"q": "widget"},
    )

    assert by_seller.status_code == 200
    assert by_seller.json()["total"] == 2
    assert by_search.status_code == 200
    assert {item["name"] for item in by_search.json()["items"]} == {
        "Widget",
        "Widget Pro",
    }


async def test_get_product_returns_item(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    product = await _add_product(session_factory)

    response = await client.get(
        f"/api/v1/catalog/products/{product.id.value}",
        headers=_headers(),
    )

    assert response.status_code == 200
    assert response.json()["productId"] == str(product.id.value)


async def test_get_unknown_product_returns_problem_404(
    client: AsyncClient,
) -> None:
    response = await client.get(
        f"/api/v1/catalog/products/{uuid4()}",
        headers=_headers(),
    )

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["title"] == "Not Found"


async def test_identity_headers_are_required(client: AsyncClient) -> None:
    response = await client.get("/api/v1/catalog/products")

    assert response.status_code == 401
    assert response.json()["status"] == 401


async def test_courier_cannot_read_catalog(client: AsyncClient) -> None:
    response = await client.get(
        "/api/v1/catalog/products",
        headers=_headers(role="courier"),
    )

    assert response.status_code == 403


async def test_invalid_pagination_returns_problem_400(client: AsyncClient) -> None:
    response = await client.get(
        "/api/v1/catalog/products",
        headers=_headers(),
        params={"pageSize": 0},
    )

    assert response.status_code == 400
    assert response.json()["title"] == "Bad Request"


async def test_tenant_scoping_hides_foreign_products(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    visible = await _add_product(session_factory, tenant_id="tenant-1")
    hidden = await _add_product(session_factory, name="Hidden", tenant_id="tenant-2")
    await _add_product(session_factory, name="Global", tenant_id=None)

    listing = await client.get(
        "/api/v1/catalog/products",
        headers=_headers(tenant_id="tenant-1"),
    )
    hidden_detail = await client.get(
        f"/api/v1/catalog/products/{hidden.id.value}",
        headers=_headers(tenant_id="tenant-1"),
    )

    assert listing.status_code == 200
    assert str(visible.id.value) in {
        item["productId"] for item in listing.json()["items"]
    }
    assert {item["name"] for item in listing.json()["items"]} == {"Widget", "Global"}
    assert hidden_detail.status_code == 404
