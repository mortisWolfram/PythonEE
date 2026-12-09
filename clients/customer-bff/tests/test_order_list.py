"""Tests for ``GET /customer/orders`` (the caller's own order list)."""

from __future__ import annotations

import pytest
from _support import (
    HEADERS,
    ORDER_ID,
    FakeCore,
    client,
    make_app,
    order_list_page,
)
from test_orders_contract import _openapi_validator

from bff_kit import ProblemError


async def test_list_orders_returns_page_and_proxies_core() -> None:
    core = FakeCore(page=order_list_page())
    app = make_app(core=core)

    async with client(app) as http:
        response = await http.get("/customer/orders", headers=HEADERS)

    assert response.status_code == 200
    body = response.json()

    # Response validates against the published contract, and carries no
    # per-order status URL or other undocumented fields.
    _openapi_validator("OrderPage").validate(body)
    assert body["page"] == 1
    assert body["pageSize"] == 20
    assert body["total"] == 1
    assert [item["orderId"] for item in body["items"]] == [str(ORDER_ID)]
    assert "statusUrl" not in body["items"][0]

    (call,) = core.calls
    assert call["path"] == "/api/v1/orders"
    assert call["params"] == {
        "page": 1,
        "pageSize": 20,
        "customerId": HEADERS["X-User-Id"],
    }
    identity = call["identity"]
    assert str(identity.user_id) == HEADERS["X-User-Id"]
    assert identity.role == "customer"
    assert identity.tenant_id == HEADERS["X-Tenant-Id"]


async def test_list_orders_forwards_filters() -> None:
    core = FakeCore(page=order_list_page())
    app = make_app(core=core)

    async with client(app) as http:
        response = await http.get(
            "/customer/orders?page=2&pageSize=5&status=shipped", headers=HEADERS
        )

    assert response.status_code == 200
    (call,) = core.calls
    assert call["params"] == {
        "page": 2,
        "pageSize": 5,
        "customerId": HEADERS["X-User-Id"],
        "status": "shipped",
    }


@pytest.mark.parametrize("query", ["pageSize=101", "page=0"])
async def test_list_orders_rejects_invalid_pagination(query: str) -> None:
    core = FakeCore(page=order_list_page())
    app = make_app(core=core)

    async with client(app) as http:
        response = await http.get(f"/customer/orders?{query}", headers=HEADERS)

    assert response.status_code == 422
    assert core.calls == []


async def test_list_orders_missing_identity_is_unauthorized() -> None:
    core = FakeCore(page=order_list_page())
    app = make_app(core=core)

    async with client(app) as http:
        response = await http.get("/customer/orders")

    assert response.status_code == 401
    assert core.calls == []


async def test_list_orders_wrong_role_is_forbidden() -> None:
    core = FakeCore(page=order_list_page())
    app = make_app(core=core)

    async with client(app) as http:
        response = await http.get("/customer/orders", headers={**HEADERS, "X-User-Role": "seller"})

    assert response.status_code == 403
    assert core.calls == []


@pytest.mark.parametrize("upstream_status", [403, 404])
async def test_list_orders_passes_core_client_errors_through(
    upstream_status: int,
) -> None:
    core = FakeCore(error=ProblemError(upstream_status, "Core says no", detail="nope"))
    app = make_app(core=core)

    async with client(app) as http:
        response = await http.get("/customer/orders", headers=HEADERS)

    assert response.status_code == upstream_status
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["detail"] == "nope"


async def test_list_orders_malformed_core_body_is_bad_gateway() -> None:
    core = FakeCore(page={"page": 1, "pageSize": 20, "total": 1})
    app = make_app(core=core)

    async with client(app) as http:
        response = await http.get("/customer/orders", headers=HEADERS)

    assert response.status_code == 502
    assert response.headers["content-type"].startswith("application/problem+json")
