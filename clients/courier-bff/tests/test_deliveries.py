"""Unit tests for the courier delivery endpoints (read + mark-delivered command).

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
from courier_bff.main import app

MANIFEST_PATH = Path(__file__).resolve().parents[1] / "client-manifest.yaml"
USER_ID = UUID("22222222-2222-4222-8222-222222222222")
OTHER_USER_ID = UUID("66666666-6666-4666-8666-666666666666")
DELIVERY_ID = UUID("44444444-4444-4444-8444-444444444444")
ORDER_ID = UUID("55555555-5555-4555-8555-555555555555")
PRODUCT_ID = "4f4f4f4f-4f4f-4f4f-8f4f-4f4f4f4f4f4f"
IDEMPOTENCY_KEY = "00000000-0000-4000-8000-00000000000a"
TENANT_ID = "tenant-1"

HEADERS = {
    "X-User-Id": str(USER_ID),
    "X-User-Role": "courier",
    "X-Tenant-Id": TENANT_ID,
}


def _address() -> dict[str, Any]:
    return {
        "country": "RU",
        "city": "Moscow",
        "street": "Tverskaya",
        "building": "1",
        "apartment": "10",
        "postalCode": "101000",
    }


def _recipient() -> dict[str, Any]:
    return {"name": "Ivan Petrov", "phone": "+79991234567"}


def _order_summary() -> dict[str, Any]:
    return {
        "itemsCount": 1,
        "items": [{"productId": PRODUCT_ID, "name": "Widget", "quantity": 2}],
    }


def _delivery_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "deliveryId": str(DELIVERY_ID),
        "orderId": str(ORDER_ID),
        "courierId": str(USER_ID),
        "status": "assigned",
        "address": _address(),
        "recipient": _recipient(),
        "orderSummary": _order_summary(),
        "assignedAt": "2026-01-01T00:00:00Z",
        "version": 1,
    }
    body.update(overrides)
    return body


def _page_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "items": [_delivery_body()],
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


# --- GET /courier/deliveries -------------------------------------------------


async def test_list_deliveries_calls_core_with_courier_scope(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore(_page_body())
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)

    async with _client() as client:
        response = await client.get(
            "/courier/deliveries", params={"page": 2, "pageSize": 5}, headers=HEADERS
        )

    assert response.status_code == 200
    (call,) = core.calls
    assert call["path"] == "/api/v1/deliveries"
    assert call["params"] == {"page": 2, "pageSize": 5, "courierId": str(USER_ID)}
    identity = call["identity"]
    assert identity.user_id == USER_ID
    assert identity.role == "courier"
    assert identity.tenant_id == TENANT_ID
    assert producer.sent == []


async def test_list_status_filter_is_forwarded_only_when_given(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore(_page_body())
    install_runtime(core=core, producer=FakeProducer())

    async with _client() as client:
        await client.get("/courier/deliveries", headers=HEADERS)
        await client.get(
            "/courier/deliveries", params={"status": "picked_up"}, headers=HEADERS
        )

    first, second = core.calls
    assert "status" not in first["params"]
    assert second["params"]["status"] == "picked_up"


async def test_list_response_is_delivery_page_in_camel_case(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore(_page_body())
    install_runtime(core=core, producer=FakeProducer())

    async with _client() as client:
        response = await client.get("/courier/deliveries", headers=HEADERS)

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"items", "page", "pageSize", "total"}
    assert body["page"] == 1
    assert body["pageSize"] == 20
    assert body["total"] == 1
    (delivery,) = body["items"]
    assert set(delivery) == {
        "deliveryId",
        "orderId",
        "courierId",
        "status",
        "address",
        "recipient",
        "orderSummary",
        "assignedAt",
        "deliveredAt",
        "version",
    }
    assert delivery["deliveryId"] == str(DELIVERY_ID)
    assert delivery["orderId"] == str(ORDER_ID)
    assert delivery["courierId"] == str(USER_ID)
    assert delivery["status"] == "assigned"
    assert delivery["deliveredAt"] is None
    assert delivery["address"] == _address()
    assert delivery["recipient"] == _recipient()
    assert delivery["orderSummary"] == _order_summary()


async def test_list_page_size_over_limit_is_rejected(
    install_runtime: Callable[..., None],
) -> None:
    """Actual behaviour: FastAPI query validation answers 422 (problem+json)."""
    core = FakeCore(_page_body())
    install_runtime(core=core, producer=FakeProducer())

    async with _client() as client:
        response = await client.get(
            "/courier/deliveries", params={"pageSize": 101}, headers=HEADERS
        )

    assert response.status_code == 422
    assert response.headers["content-type"].startswith("application/problem+json")
    assert core.calls == []


async def test_list_without_identity_headers_is_unauthorized(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore(_page_body())
    install_runtime(core=core, producer=FakeProducer())

    async with _client() as client:
        response = await client.get("/courier/deliveries")

    assert response.status_code == 401
    assert response.json()["title"] == "Unauthorized"
    assert core.calls == []


async def test_customer_role_is_forbidden_for_courier_bff(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore(_page_body())
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)

    async with _client() as client:
        response = await client.get(
            "/courier/deliveries", headers={**HEADERS, "X-User-Role": "customer"}
        )

    assert response.status_code == 403
    assert "customer" in response.json()["detail"]
    assert core.calls == []
    assert producer.sent == []


# --- GET /courier/deliveries/{id} --------------------------------------------


async def test_get_delivery_requests_core_by_id(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore(_delivery_body())
    install_runtime(core=core, producer=FakeProducer())

    async with _client() as client:
        response = await client.get(f"/courier/deliveries/{DELIVERY_ID}", headers=HEADERS)

    assert response.status_code == 200
    (call,) = core.calls
    assert call["path"] == f"/api/v1/deliveries/{DELIVERY_ID}"
    assert call["params"] is None
    body = response.json()
    assert body["deliveryId"] == str(DELIVERY_ID)
    assert body["status"] == "assigned"
    assert body["version"] == 1


@pytest.mark.parametrize("upstream_status", [403, 404])
async def test_get_delivery_passes_core_errors_through(
    install_runtime: Callable[..., None],
    upstream_status: int,
) -> None:
    core = FakeCore(error=ProblemError(upstream_status, "Core says no", detail="nope"))
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)

    async with _client() as client:
        response = await client.get(f"/courier/deliveries/{DELIVERY_ID}", headers=HEADERS)

    assert response.status_code == upstream_status
    body = response.json()
    assert body["title"] == "Core says no"
    assert body["detail"] == "nope"
    assert producer.sent == []


# --- POST /courier/deliveries/{id}/delivered ---------------------------------


async def test_delivered_without_idempotency_key_is_bad_request(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore(_delivery_body())
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)

    async with _client() as client:
        response = await client.post(
            f"/courier/deliveries/{DELIVERY_ID}/delivered", headers=HEADERS
        )

    assert response.status_code == 400
    assert response.json()["title"] == "Bad Request"
    assert producer.sent == []
    assert core.calls == []


async def test_delivered_with_invalid_idempotency_key_is_bad_request(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore(_delivery_body())
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)

    async with _client() as client:
        response = await client.post(
            f"/courier/deliveries/{DELIVERY_ID}/delivered",
            headers={**HEADERS, "Idempotency-Key": "not-a-uuid"},
        )

    assert response.status_code == 400
    assert response.json()["detail"] == "Idempotency-Key must be a UUID"
    assert producer.sent == []
    assert core.calls == []


@pytest.mark.parametrize("upstream_status", [403, 404])
async def test_delivered_preflight_errors_pass_through_without_publish(
    install_runtime: Callable[..., None],
    upstream_status: int,
) -> None:
    core = FakeCore(error=ProblemError(upstream_status, "Core says no", detail="nope"))
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)

    async with _client() as client:
        response = await client.post(
            f"/courier/deliveries/{DELIVERY_ID}/delivered",
            headers={**HEADERS, "Idempotency-Key": IDEMPOTENCY_KEY},
        )

    assert response.status_code == upstream_status
    assert response.json()["detail"] == "nope"
    assert producer.sent == []
    assert len(core.calls) == 1


@pytest.mark.parametrize("status", ["pending_assignment", "failed"])
async def test_delivered_conflicts_for_non_deliverable_statuses(
    install_runtime: Callable[..., None],
    status: str,
) -> None:
    core = FakeCore(_delivery_body(status=status))
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)

    async with _client() as client:
        response = await client.post(
            f"/courier/deliveries/{DELIVERY_ID}/delivered",
            headers={**HEADERS, "Idempotency-Key": IDEMPOTENCY_KEY},
        )

    assert response.status_code == 409
    assert response.json()["title"] == "Conflict"
    assert "cannot be marked delivered" in response.json()["detail"]
    assert producer.sent == []


async def test_delivered_publishes_command_after_preflight(
    install_runtime: Callable[..., None],
) -> None:
    trace: list[str] = []
    core = FakeCore(_delivery_body(status="assigned"), trace=trace)
    producer = FakeProducer(trace=trace)
    install_runtime(core=core, producer=producer)

    async with _client() as client:
        response = await client.post(
            f"/courier/deliveries/{DELIVERY_ID}/delivered",
            headers={**HEADERS, "Idempotency-Key": IDEMPOTENCY_KEY},
        )

    assert response.status_code == 202
    assert response.json() == {
        "deliveryId": str(DELIVERY_ID),
        "statusUrl": f"/courier/deliveries/{DELIVERY_ID}",
    }
    # The core pre-flight strictly precedes the Kafka publish.
    assert trace == ["core.get", "producer.send"]
    (call,) = core.calls
    assert call["path"] == f"/api/v1/deliveries/{DELIVERY_ID}"
    assert call["params"] is None

    (sent,) = producer.sent
    assert sent["topic"] == "delivery.commands.mark-delivered.v1"
    assert sent["key"] == str(DELIVERY_ID)
    envelope = sent["envelope"]
    assert envelope.type == "delivery.commands.mark-delivered"
    assert envelope.producer == "courier-bff"
    assert envelope.payload == {
        "deliveryId": str(DELIVERY_ID),
        "courierId": str(USER_ID),
    }
    assert envelope.message_id == UUID(IDEMPOTENCY_KEY)
    assert envelope.tenant_id == TENANT_ID
    assert envelope.capabilities == ["delivery.delivery.complete.own"]


@pytest.mark.parametrize("status", ["assigned", "picked_up"])
async def test_delivered_allowed_statuses_publish(
    install_runtime: Callable[..., None],
    status: str,
) -> None:
    core = FakeCore(_delivery_body(status=status))
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)

    async with _client() as client:
        response = await client.post(
            f"/courier/deliveries/{DELIVERY_ID}/delivered",
            headers={**HEADERS, "Idempotency-Key": IDEMPOTENCY_KEY},
        )

    assert response.status_code == 202
    assert len(producer.sent) == 1


async def test_delivered_is_idempotent_when_already_delivered(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore(_delivery_body(status="delivered", deliveredAt="2026-01-02T00:00:00Z"))
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)

    async with _client() as client:
        response = await client.post(
            f"/courier/deliveries/{DELIVERY_ID}/delivered",
            headers={**HEADERS, "Idempotency-Key": IDEMPOTENCY_KEY},
        )

    assert response.status_code == 202
    assert response.json() == {
        "deliveryId": str(DELIVERY_ID),
        "statusUrl": f"/courier/deliveries/{DELIVERY_ID}",
    }
    assert producer.sent == []


@pytest.mark.parametrize(
    "preflight_body",
    [
        # Missing required Delivery fields.
        {"deliveryId": str(DELIVERY_ID)},
        # Not an object at all.
        ["not", "an", "object"],
    ],
)
async def test_delivered_malformed_preflight_body_is_bad_gateway(
    install_runtime: Callable[..., None],
    preflight_body: Any,
) -> None:
    core = FakeCore(preflight_body)
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)

    async with _client() as client:
        response = await client.post(
            f"/courier/deliveries/{DELIVERY_ID}/delivered",
            headers={**HEADERS, "Idempotency-Key": IDEMPOTENCY_KEY},
        )

    assert response.status_code == 502
    assert producer.sent == []


async def test_delivered_publish_failure_is_service_unavailable(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore(_delivery_body())
    producer = FakeProducer(error=RuntimeError("kafka is down"))
    install_runtime(core=core, producer=producer)

    async with _client() as client:
        response = await client.post(
            f"/courier/deliveries/{DELIVERY_ID}/delivered",
            headers={**HEADERS, "Idempotency-Key": IDEMPOTENCY_KEY},
        )

    assert response.status_code == 503
    assert producer.sent == []


async def test_delivered_courier_id_comes_from_identity_not_body(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore(_delivery_body())
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)

    async with _client() as client:
        response = await client.post(
            f"/courier/deliveries/{DELIVERY_ID}/delivered",
            params={"courierId": str(OTHER_USER_ID)},
            content=b'{"courierId": "' + str(OTHER_USER_ID).encode() + b'"}',
            headers={
                **HEADERS,
                "Idempotency-Key": IDEMPOTENCY_KEY,
                "Content-Type": "application/json",
            },
        )

    assert response.status_code == 202
    (sent,) = producer.sent
    assert sent["envelope"].payload["courierId"] == str(USER_ID)
    assert str(OTHER_USER_ID) not in str(sent["envelope"].payload)


async def test_missing_core_is_service_unavailable(
    install_runtime: Callable[..., None],
) -> None:
    producer = FakeProducer()
    install_runtime(core=None, producer=producer)

    async with _client() as client:
        response = await client.get("/courier/deliveries", headers=HEADERS)

    assert response.status_code == 503
    assert producer.sent == []


async def test_missing_producer_is_service_unavailable_after_preflight(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore(_delivery_body())
    install_runtime(core=core, producer=None)

    async with _client() as client:
        response = await client.post(
            f"/courier/deliveries/{DELIVERY_ID}/delivered",
            headers={**HEADERS, "Idempotency-Key": IDEMPOTENCY_KEY},
        )

    assert response.status_code == 503
    # The pre-flight succeeded; only the publish step found no producer.
    assert len(core.calls) == 1
