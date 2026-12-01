from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from bff_kit import Identity, ProblemError
from customer_bff.main import app

CUSTOMER_ID = UUID("22222222-2222-4222-8222-222222222222")
SELLER_ID = "5f5f5f5f-5f5f-4f5f-8f5f-5f5f5f5f5f5f"
PRODUCT_ID = "4f4f4f4f-4f4f-4f4f-8f4f-4f4f4f4f4f4f"

CATALOG_ITEM: dict[str, Any] = {
    "productId": PRODUCT_ID,
    "sellerId": SELLER_ID,
    "name": "Widget",
    "price": {"amount": "100.00", "currency": "RUB"},
    "availableQuantity": 10,
}
CATALOG_PAGE: dict[str, Any] = {
    "items": [CATALOG_ITEM],
    "page": 1,
    "pageSize": 20,
    "total": 1,
}
HEADERS = {
    "X-User-Id": str(CUSTOMER_ID),
    "X-User-Role": "customer",
}


class FakeCore:
    def __init__(
        self,
        payload: dict[str, Any] | None,
        *,
        error: ProblemError | None = None,
    ) -> None:
        self.payload = payload
        self.error = error
        self.calls: list[dict[str, Any]] = []

    async def get(
        self,
        path: str,
        *,
        identity: Identity | None = None,
        params: dict[str, Any] | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        self.calls.append(
            {
                "path": path,
                "identity": identity,
                "params": params,
                "request_id": request_id,
            }
        )
        if self.error is not None:
            raise self.error
        assert self.payload is not None
        return self.payload


@pytest.fixture
def install_core(monkeypatch: pytest.MonkeyPatch) -> Callable[..., FakeCore]:
    def install(
        payload: dict[str, Any] | None,
        *,
        error: ProblemError | None = None,
    ) -> FakeCore:
        core = FakeCore(payload, error=error)
        monkeypatch.setattr(app.state, "core", core, raising=False)
        return core

    return install


def test_list_catalog_proxies_filters_and_identity(
    install_core: Callable[..., FakeCore],
) -> None:
    core = install_core(CATALOG_PAGE)
    client = TestClient(app)

    response = client.get(
        "/customer/catalog",
        headers={**HEADERS, "X-Request-Id": "req-1"},
        params={
            "page": 2,
            "pageSize": 5,
            "sellerId": SELLER_ID,
            "q": "wid",
        },
    )

    assert response.status_code == 200
    assert response.json() == CATALOG_PAGE

    call = core.calls[0]
    assert call["path"] == "/api/v1/catalog/products"
    assert call["params"] == {
        "page": 2,
        "pageSize": 5,
        "sellerId": SELLER_ID,
        "q": "wid",
    }
    assert call["request_id"] == "req-1"
    identity: Identity = call["identity"]
    assert identity.user_id == CUSTOMER_ID
    assert identity.role == "customer"


def test_list_catalog_omits_empty_filters(
    install_core: Callable[..., FakeCore],
) -> None:
    core = install_core(CATALOG_PAGE)

    response = TestClient(app).get("/customer/catalog", headers=HEADERS)

    assert response.status_code == 200
    assert core.calls[0]["params"] == {"page": 1, "pageSize": 20}


def test_get_catalog_product_proxies_path(
    install_core: Callable[..., FakeCore],
) -> None:
    core = install_core(CATALOG_ITEM)

    response = TestClient(app).get(
        f"/customer/catalog/{PRODUCT_ID}",
        headers=HEADERS,
    )

    assert response.status_code == 200
    assert response.json() == CATALOG_ITEM
    assert core.calls[0]["path"] == f"/api/v1/catalog/products/{PRODUCT_ID}"


def test_catalog_requires_identity(
    install_core: Callable[..., FakeCore],
) -> None:
    install_core(CATALOG_PAGE)

    response = TestClient(app).get("/customer/catalog")

    assert response.status_code == 401
    assert response.json()["title"] == "Unauthorized"


def test_catalog_rejects_wrong_role(
    install_core: Callable[..., FakeCore],
) -> None:
    install_core(CATALOG_PAGE)

    response = TestClient(app).get(
        "/customer/catalog",
        headers={"X-User-Id": str(CUSTOMER_ID), "X-User-Role": "seller"},
    )

    assert response.status_code == 403
    assert response.json()["title"] == "Forbidden"


def test_catalog_maps_core_problem(
    install_core: Callable[..., FakeCore],
) -> None:
    install_core(
        None,
        error=ProblemError(404, "Not Found", detail="product not found"),
    )

    response = TestClient(app).get(
        f"/customer/catalog/{PRODUCT_ID}",
        headers=HEADERS,
    )

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["detail"] == "product not found"


def test_catalog_validates_pagination(
    install_core: Callable[..., FakeCore],
) -> None:
    install_core(CATALOG_PAGE)

    response = TestClient(app).get(
        "/customer/catalog",
        headers=HEADERS,
        params={"pageSize": 0},
    )

    assert response.status_code == 422
    assert response.json()["title"] == "Unprocessable Entity"
