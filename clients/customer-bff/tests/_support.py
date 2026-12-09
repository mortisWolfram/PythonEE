"""Shared helpers for customer-bff tests (local app, fakes, fixtures)."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
from fastapi import FastAPI

from bff_kit import ProblemError, load_manifest
from bff_kit.errors import install_error_handlers, install_request_id_middleware
from customer_bff.orders import router as orders_router
from customer_bff.realtime import OrderStatusHub

MANIFEST_PATH = Path(__file__).resolve().parents[1] / "client-manifest.yaml"
CUSTOMER_ID = UUID("22222222-2222-4222-8222-222222222222")
ORDER_ID = UUID("33333333-3333-4333-8333-333333333333")
PRODUCT_ID = "4f4f4f4f-4f4f-4f4f-8f4f-4f4f4f4f4f4f"
SELLER_ID = "6f6f6f6f-6f6f-4f6f-8f6f-6f6f6f6f6f6f"
TENANT_ID = "tenant-1"

HEADERS = {
    "X-User-Id": str(CUSTOMER_ID),
    "X-User-Role": "customer",
    "X-Tenant-Id": TENANT_ID,
}


def order_body() -> dict[str, Any]:
    return {
        "orderId": str(ORDER_ID),
        "customerId": str(CUSTOMER_ID),
        "status": "shipped",
        "items": [
            {
                "productId": PRODUCT_ID,
                "sellerId": SELLER_ID,
                "name": "Widget",
                "quantity": 2,
                "unitPrice": {"amount": "100.00", "currency": "RUB"},
                "shipped": True,
            }
        ],
        "totalAmount": {"amount": "200.00", "currency": "RUB"},
        "deliveryAddress": {
            "country": "RU",
            "city": "Москва",
            "street": "Тверская",
            "building": "1",
            "apartment": "10",
            "postalCode": "101000",
        },
        "recipient": {"name": "Иван Иванов", "phone": "+79990000000"},
        "createdAt": "2026-01-01T00:00:00Z",
        "shippedAt": "2026-01-02T00:00:00Z",
        "deliveredAt": None,
        "version": 3,
    }


def order_list_page() -> dict[str, Any]:
    return {
        "items": [order_body()],
        "page": 1,
        "pageSize": 20,
        "total": 1,
    }


def status_body(
    *,
    version: int = 3,
    status: str = "shipped",
    changed_at: str = "2026-01-02T00:00:00Z",
) -> dict[str, Any]:
    return {
        "orderId": str(ORDER_ID),
        "status": status,
        "version": version,
        "changedAt": changed_at,
    }


class FakeCore:
    """Stands in for ``CoreClient``: records calls, returns or raises."""

    def __init__(
        self,
        *,
        order: Any = None,
        status: Any = None,
        page: Any = None,
        error: ProblemError | None = None,
    ) -> None:
        self.order = order
        self.status = status
        self.page = page
        self.error = error
        self.calls: list[dict[str, Any]] = []

    async def get(
        self,
        path: str,
        *,
        identity: Any = None,
        params: dict[str, Any] | None = None,
        request_id: str | None = None,
    ) -> Any:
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
        if path.endswith("/status"):
            return self.status
        if path == "/api/v1/orders":
            return self.page
        return self.order


def make_app(
    *, core: FakeCore | None = None, hub: OrderStatusHub | None = None
) -> FastAPI:
    app = FastAPI()
    install_request_id_middleware(app)
    install_error_handlers(app)
    app.include_router(orders_router)
    app.state.manifest = load_manifest(MANIFEST_PATH)
    app.state.core = core
    app.state.order_status_hub = hub
    return app


def client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    )
