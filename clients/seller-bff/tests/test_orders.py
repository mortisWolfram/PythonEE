"""Unit tests for the seller order endpoints (read + ship command).

The app is assembled without its lifespan, so no Kafka producer or core HTTP
client is started: ``app.state.core`` / ``app.state.producer`` are replaced by
in-process fakes that record every call.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import pytest

from bff_kit import ProblemError, load_manifest
from seller_bff.main import app

MANIFEST_PATH = Path(__file__).resolve().parents[1] / "client-manifest.yaml"
USER_ID = UUID("11111111-1111-4111-8111-111111111111")
ORDER_ID = UUID("33333333-3333-4333-8333-333333333333")
PRODUCT_ID = "4f4f4f4f-4f4f-4f4f-8f4f-4f4f4f4f4f4f"
IDEMPOTENCY_KEY = "00000000-0000-4000-8000-000000000009"
TENANT_ID = "tenant-1"

HEADERS = {
    "X-User-Id": str(USER_ID),
    "X-User-Role": "seller",
    "X-Tenant-Id": TENANT_ID,
}


def _line_item() -> dict[str, Any]:
    return {
        "productId": PRODUCT_ID,
        "name": "Widget",
        "quantity": 2,
        "unitPrice": {"amount": "100.00", "currency": "RUB"},
        "shipped": False,
    }


def _order_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "orderId": str(ORDER_ID),
        "status": "new",
        "items": [_line_item()],
        "createdAt": "2026-01-01T00:00:00Z",
        "version": 1,
    }
    body.update(overrides)
    return body


def _page_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "items": [_order_body()],
        "page": 1,
        "pageSize": 20,
        "total": 1,
    }
    body.update(overrides)
    return body


class FakeCore:
    """Stands in for ``CoreClient``: records calls, returns or raises."""

    def __init__(
        self,
        response: Any = None,
        *,
        error: ProblemError | None = None,
        trace: list[str] | None = None,
    ) -> None:
        self.response = response
        self.error = error
        self.trace = trace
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
            {"path": path, "identity": identity, "params": params, "request_id": request_id}
        )
        if self.trace is not None:
            self.trace.append("core.get")
        if self.error is not None:
            raise self.error
        return self.response


class FakeProducer:
    """Stands in for ``CommandProducer``: records sends (or their failure)."""

    def __init__(self, *, error: Exception | None = None, trace: list[str] | None = None) -> None:
        self.error = error
        self.trace = trace
        self.sent: list[dict[str, Any]] = []

    async def send(self, topic: str, *, key: str, envelope: Any) -> None:
        if self.trace is not None:
            self.trace.append("producer.send")
        if self.error is not None:
            raise self.error
        self.sent.append({"topic": topic, "key": key, "envelope": envelope})


@pytest.fixture
def install_runtime(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    manifest = load_manifest(MANIFEST_PATH)

    def install(
        *,
        core: FakeCore | None = None,
        producer: FakeProducer | None = None,
    ) -> None:
        monkeypatch.setattr(app.state, "manifest", manifest, raising=False)
        monkeypatch.setattr(app.state, "core", core, raising=False)
        monkeypatch.setattr(app.state, "producer", producer, raising=False)

    return install


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


# --- GET /seller/orders ------------------------------------------------------


async def test_list_seller_orders_calls_core_with_seller_scope(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore(_page_body())
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)

    async with _client() as client:
        response = await client.get(
            "/seller/orders", params={"page": 2, "pageSize": 5}, headers=HEADERS
        )

    assert response.status_code == 200
    (call,) = core.calls
    assert call["path"] == "/api/v1/orders"
    assert call["params"] == {"page": 2, "pageSize": 5, "sellerId": str(USER_ID)}
    identity = call["identity"]
    assert identity.user_id == USER_ID
    assert identity.role == "seller"
    assert identity.tenant_id == TENANT_ID
    assert producer.sent == []


async def test_list_status_filter_is_forwarded_only_when_given(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore(_page_body())
    install_runtime(core=core, producer=FakeProducer())

    async with _client() as client:
        await client.get("/seller/orders", headers=HEADERS)
        await client.get("/seller/orders", params={"status": "shipped"}, headers=HEADERS)

    first, second = core.calls
    assert "status" not in first["params"]
    assert second["params"]["status"] == "shipped"


async def test_list_response_is_seller_order_page_in_camel_case(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore(_page_body())
    install_runtime(core=core, producer=FakeProducer())

    async with _client() as client:
        response = await client.get("/seller/orders", headers=HEADERS)

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"items", "page", "pageSize", "total"}
    assert body["page"] == 1
    assert body["pageSize"] == 20
    assert body["total"] == 1
    (order,) = body["items"]
    assert set(order) == {
        "orderId",
        "status",
        "items",
        "createdAt",
        "shippedAt",
        "deliveredAt",
        "version",
    }
    assert order["orderId"] == str(ORDER_ID)
    assert order["status"] == "new"
    (line,) = order["items"]
    assert set(line) == {"productId", "name", "quantity", "unitPrice", "shipped"}
    assert line["unitPrice"] == {"amount": "100.00", "currency": "RUB"}


async def test_list_page_size_over_limit_is_rejected(
    install_runtime: Callable[..., None],
) -> None:
    """Actual behaviour: FastAPI query validation answers 422 (problem+json)."""
    core = FakeCore(_page_body())
    install_runtime(core=core, producer=FakeProducer())

    async with _client() as client:
        response = await client.get(
            "/seller/orders", params={"pageSize": 101}, headers=HEADERS
        )

    assert response.status_code == 422
    assert response.headers["content-type"].startswith("application/problem+json")
    assert core.calls == []


# --- GET /seller/orders/{id} -------------------------------------------------


async def test_get_seller_order_requests_core_by_id(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore(_order_body())
    install_runtime(core=core, producer=FakeProducer())

    async with _client() as client:
        response = await client.get(f"/seller/orders/{ORDER_ID}", headers=HEADERS)

    assert response.status_code == 200
    (call,) = core.calls
    assert call["path"] == f"/api/v1/orders/{ORDER_ID}"
    assert call["params"] is None
    body = response.json()
    assert body["orderId"] == str(ORDER_ID)
    assert body["status"] == "new"
    assert body["version"] == 1


@pytest.mark.parametrize("upstream_status", [403, 404])
async def test_get_seller_order_passes_core_errors_through(
    install_runtime: Callable[..., None],
    upstream_status: int,
) -> None:
    core = FakeCore(
        error=ProblemError(upstream_status, "Core says no", detail="nope")
    )
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)

    async with _client() as client:
        response = await client.get(f"/seller/orders/{ORDER_ID}", headers=HEADERS)

    assert response.status_code == upstream_status
    body = response.json()
    assert body["title"] == "Core says no"
    assert body["detail"] == "nope"
    assert producer.sent == []


# --- POST /seller/orders/{id}/ship ------------------------------------------


async def test_ship_without_idempotency_key_is_bad_request(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore(_order_body())
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)

    async with _client() as client:
        response = await client.post(f"/seller/orders/{ORDER_ID}/ship", headers=HEADERS)

    assert response.status_code == 400
    assert response.json()["title"] == "Bad Request"
    assert producer.sent == []
    assert core.calls == []


async def test_ship_with_invalid_idempotency_key_is_bad_request(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore(_order_body())
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)

    async with _client() as client:
        response = await client.post(
            f"/seller/orders/{ORDER_ID}/ship",
            headers={**HEADERS, "Idempotency-Key": "not-a-uuid"},
        )

    assert response.status_code == 400
    assert response.json()["detail"] == "Idempotency-Key must be a UUID"
    assert producer.sent == []
    assert core.calls == []


async def test_ship_success_publishes_command_after_preflight(
    install_runtime: Callable[..., None],
) -> None:
    trace: list[str] = []
    core = FakeCore(_order_body(), trace=trace)
    producer = FakeProducer(trace=trace)
    install_runtime(core=core, producer=producer)

    async with _client() as client:
        response = await client.post(
            f"/seller/orders/{ORDER_ID}/ship",
            headers={**HEADERS, "Idempotency-Key": IDEMPOTENCY_KEY},
        )

    assert response.status_code == 202
    assert response.json() == {
        "orderId": str(ORDER_ID),
        "statusUrl": f"/seller/orders/{ORDER_ID}",
    }
    # The core pre-flight strictly precedes the Kafka publish.
    assert trace == ["core.get", "producer.send"]
    (call,) = core.calls
    assert call["path"] == f"/api/v1/orders/{ORDER_ID}"

    (sent,) = producer.sent
    assert sent["topic"] == "orders.commands.ship.v1"
    assert sent["key"] == str(ORDER_ID)
    envelope = sent["envelope"]
    assert envelope.type == "orders.commands.ship"
    assert envelope.payload == {"orderId": str(ORDER_ID), "sellerId": str(USER_ID)}
    assert envelope.message_id == UUID(IDEMPOTENCY_KEY)
    assert envelope.tenant_id == TENANT_ID
    assert "orders.order.ship.own" in envelope.capabilities


@pytest.mark.parametrize(
    ("upstream_status", "expected_status"),
    [
        (403, 403),
        (404, 404),
        (500, 503),
        (504, 504),
        # Core 401 is deliberately NOT passed through: see ``_upstream_problem``
        # (any unexpected 4xx from upstream becomes 502).
        (401, 502),
    ],
)
async def test_ship_preflight_core_errors_are_mapped(
    install_runtime: Callable[..., None],
    upstream_status: int,
    expected_status: int,
) -> None:
    core = FakeCore(
        error=ProblemError(upstream_status, "Upstream error", detail="core failed")
    )
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)

    async with _client() as client:
        response = await client.post(
            f"/seller/orders/{ORDER_ID}/ship",
            headers={**HEADERS, "Idempotency-Key": IDEMPOTENCY_KEY},
        )

    assert response.status_code == expected_status
    assert producer.sent == []
    assert len(core.calls) == 1


@pytest.mark.parametrize(
    "preflight_body",
    [
        # Missing required SellerOrder fields.
        {"orderId": str(ORDER_ID)},
        # Not an object at all.
        ["not", "an", "object"],
    ],
)
async def test_ship_malformed_preflight_body_is_bad_gateway(
    install_runtime: Callable[..., None],
    preflight_body: Any,
) -> None:
    core = FakeCore(preflight_body)
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)

    async with _client() as client:
        response = await client.post(
            f"/seller/orders/{ORDER_ID}/ship",
            headers={**HEADERS, "Idempotency-Key": IDEMPOTENCY_KEY},
        )

    assert response.status_code == 502
    assert producer.sent == []


async def test_ship_publish_failure_is_service_unavailable(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore(_order_body())
    producer = FakeProducer(error=RuntimeError("kafka is down"))
    install_runtime(core=core, producer=producer)

    async with _client() as client:
        response = await client.post(
            f"/seller/orders/{ORDER_ID}/ship",
            headers={**HEADERS, "Idempotency-Key": IDEMPOTENCY_KEY},
        )

    assert response.status_code == 503
    assert producer.sent == []


# --- identity / runtime wiring ----------------------------------------------


async def test_customer_role_is_forbidden_for_seller_bff(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore(_page_body())
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)

    async with _client() as client:
        response = await client.get(
            "/seller/orders", headers={**HEADERS, "X-User-Role": "customer"}
        )

    assert response.status_code == 403
    assert "customer" in response.json()["detail"]
    assert core.calls == []
    assert producer.sent == []


async def test_missing_core_is_service_unavailable(
    install_runtime: Callable[..., None],
) -> None:
    producer = FakeProducer()
    install_runtime(core=None, producer=producer)

    async with _client() as client:
        response = await client.get("/seller/orders", headers=HEADERS)

    assert response.status_code == 503
    assert producer.sent == []


async def test_missing_producer_is_service_unavailable_after_preflight(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore(_order_body())
    install_runtime(core=core, producer=None)

    async with _client() as client:
        response = await client.post(
            f"/seller/orders/{ORDER_ID}/ship",
            headers={**HEADERS, "Idempotency-Key": IDEMPOTENCY_KEY},
        )

    assert response.status_code == 503
    # The pre-flight succeeded; only the publish step found no producer.
    assert len(core.calls) == 1
