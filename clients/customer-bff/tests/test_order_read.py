"""Tests for ``GET /customer/orders/{orderId}``.

The app is assembled locally (no lifespan) so the tests do not depend on
``customer_bff.main`` or on the shared ``bff-kit`` realtime wiring.
"""

from __future__ import annotations

import pytest
from _support import (
    HEADERS,
    ORDER_ID,
    FakeCore,
    client,
    make_app,
    order_body,
)

from bff_kit import ProblemError


async def test_get_order_proxies_core_and_returns_order() -> None:
    core = FakeCore(order=order_body())
    app = make_app(core=core)

    async with client(app) as http:
        response = await http.get(
            f"/customer/orders/{ORDER_ID}",
            headers={**HEADERS, "X-Request-Id": "req-1"},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["orderId"] == str(ORDER_ID)
    assert body["status"] == "shipped"
    assert body["version"] == 3
    assert body["totalAmount"] == {"amount": "200.00", "currency": "RUB"}
    assert body["items"][0]["sellerId"] == "6f6f6f6f-6f6f-4f6f-8f6f-6f6f6f6f6f6f"

    (call,) = core.calls
    assert call["path"] == f"/api/v1/orders/{ORDER_ID}"
    assert call["request_id"] == "req-1"
    identity = call["identity"]
    assert str(identity.user_id) == HEADERS["X-User-Id"]
    assert identity.role == "customer"
    assert identity.tenant_id == HEADERS["X-Tenant-Id"]


@pytest.mark.parametrize("upstream_status", [403, 404])
async def test_get_order_passes_core_client_errors_through(
    upstream_status: int,
) -> None:
    core = FakeCore(
        error=ProblemError(upstream_status, "Core says no", detail="nope")
    )
    app = make_app(core=core)

    async with client(app) as http:
        response = await http.get(f"/customer/orders/{ORDER_ID}", headers=HEADERS)

    assert response.status_code == upstream_status
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["detail"] == "nope"


async def test_get_order_missing_identity_is_unauthorized() -> None:
    core = FakeCore(order=order_body())
    app = make_app(core=core)

    async with client(app) as http:
        response = await http.get(f"/customer/orders/{ORDER_ID}")

    assert response.status_code == 401
    assert response.json()["title"] == "Unauthorized"
    assert core.calls == []


async def test_get_order_wrong_role_is_forbidden() -> None:
    core = FakeCore(order=order_body())
    app = make_app(core=core)

    async with client(app) as http:
        response = await http.get(
            f"/customer/orders/{ORDER_ID}",
            headers={**HEADERS, "X-User-Role": "seller"},
        )

    assert response.status_code == 403
    assert "seller" in response.json()["detail"]
    assert core.calls == []


async def test_get_order_malformed_core_body_is_bad_gateway() -> None:
    core = FakeCore(order={"orderId": str(ORDER_ID)})
    app = make_app(core=core)

    async with client(app) as http:
        response = await http.get(f"/customer/orders/{ORDER_ID}", headers=HEADERS)

    assert response.status_code == 502
    assert response.headers["content-type"].startswith("application/problem+json")


@pytest.mark.parametrize(
    ("upstream_status", "expected_status"),
    [(500, 503), (504, 504), (401, 502)],
)
async def test_get_order_maps_core_errors(
    upstream_status: int, expected_status: int
) -> None:
    core = FakeCore(
        error=ProblemError(upstream_status, "Upstream error", detail="core failed")
    )
    app = make_app(core=core)

    async with client(app) as http:
        response = await http.get(f"/customer/orders/{ORDER_ID}", headers=HEADERS)

    assert response.status_code == expected_status
