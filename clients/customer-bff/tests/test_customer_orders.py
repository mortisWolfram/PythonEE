from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from structlog.testing import capture_logs

from bff_kit import (
    ProblemError,
    message_id_from_idempotency_key,
    order_id_from_idempotency_key,
)
from customer_bff.main import app

CUSTOMER_ID = UUID("22222222-2222-4222-8222-222222222222")
PRODUCT_ID = "4f4f4f4f-4f4f-4f4f-8f4f-4f4f4f4f4f4f"
PRODUCT_ID_2 = "5f5f5f5f-5f5f-4f5f-8f5f-5f5f5f5f5f5f"
SELLER_ID = "6f6f6f6f-6f6f-4f6f-8f6f-6f6f6f6f6f6f"
IDEMPOTENCY_KEY = "00000000-0000-4000-8000-000000000001"
TENANT_ID = "tenant-1"

HEADERS = {
    "X-User-Id": str(CUSTOMER_ID),
    "X-User-Role": "customer",
    "Idempotency-Key": IDEMPOTENCY_KEY,
}
DELIVERY_ADDRESS: dict[str, str] = {
    "country": "RU",
    "city": "Москва",
    "street": "Тверская",
    "building": "1",
    "apartment": "10",
    "postalCode": "101000",
}
RECIPIENT: dict[str, str] = {
    "name": "Иван Иванов",
    "phone": "+79990000000",
}


def _catalog_item(
    product_id: str,
    *,
    name: str = "Widget",
    amount: str = "100.00",
    currency: str = "RUB",
    available_quantity: int = 10,
) -> dict[str, Any]:
    return {
        "productId": product_id,
        "sellerId": SELLER_ID,
        "name": name,
        "price": {"amount": amount, "currency": currency},
        "availableQuantity": available_quantity,
    }


def _body(
    *,
    items: list[dict[str, Any]] | None = None,
    **overrides: Any,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "items": items if items is not None else [{"productId": PRODUCT_ID, "quantity": 2}],
        "deliveryAddress": dict(DELIVERY_ADDRESS),
        "recipient": dict(RECIPIENT),
    }
    body.update(overrides)
    return body


class FakeCore:
    def __init__(
        self,
        items: dict[str, dict[str, Any]] | None = None,
        *,
        errors: dict[str, ProblemError] | None = None,
    ) -> None:
        self.items = items or {}
        self.errors = errors or {}
        self.calls: list[dict[str, Any]] = []

    async def get(
        self,
        path: str,
        *,
        identity: Any = None,
        params: dict[str, Any] | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        product_id = path.rsplit("/", 1)[-1]
        self.calls.append(
            {
                "path": path,
                "product_id": product_id,
                "identity": identity,
                "params": params,
                "request_id": request_id,
            }
        )
        error = self.errors.get(product_id)
        if error is not None:
            raise error
        return self.items[product_id]


class FakeProducer:
    def __init__(self, *, error: Exception | None = None) -> None:
        self.error = error
        self.sent: list[dict[str, Any]] = []

    async def send(self, topic: str, key: str, envelope: Any) -> None:
        if self.error is not None:
            raise self.error
        self.sent.append({"topic": topic, "key": key, "envelope": envelope})


@pytest.fixture
def install_runtime(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    def install(*, core: FakeCore | None = None, producer: FakeProducer | None = None) -> None:
        monkeypatch.setattr(app.state, "core", core, raising=False)
        monkeypatch.setattr(app.state, "producer", producer, raising=False)

    return install


def _expected_order_id() -> UUID:
    message_id = message_id_from_idempotency_key(IDEMPOTENCY_KEY)
    return order_id_from_idempotency_key(message_id)


def test_create_order_publishes_command(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore({PRODUCT_ID: _catalog_item(PRODUCT_ID)})
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)

    response = TestClient(app).post(
        "/customer/orders",
        headers={**HEADERS, "X-Tenant-Id": TENANT_ID},
        json=_body(),
    )

    assert response.status_code == 202
    order_id = _expected_order_id()
    assert response.json() == {
        "orderId": str(order_id),
        "status": "new",
        "statusUrl": f"/customer/orders/{order_id}",
    }

    assert len(producer.sent) == 1
    sent = producer.sent[0]
    assert sent["topic"] == "orders.commands.create.v1"
    assert sent["key"] == str(order_id)

    envelope = sent["envelope"]
    assert envelope.message_id == message_id_from_idempotency_key(IDEMPOTENCY_KEY)
    assert envelope.type == "orders.commands.create"
    assert envelope.version == 1
    assert envelope.producer == "customer-bff"
    assert envelope.tenant_id == TENANT_ID
    assert envelope.capabilities == ["orders.order.create"]

    payload = envelope.payload
    assert payload["orderId"] == str(order_id)
    assert payload["customerId"] == str(CUSTOMER_ID)
    assert payload["deliveryAddress"] == DELIVERY_ADDRESS
    assert payload["recipient"] == RECIPIENT
    assert payload["items"] == [{"productId": PRODUCT_ID, "quantity": 2}]
    assert "unitPrice" not in payload["items"][0]
    assert "sellerId" not in payload["items"][0]


def test_same_idempotency_key_reuses_order_and_message_id(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore({PRODUCT_ID: _catalog_item(PRODUCT_ID)})
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)
    client = TestClient(app)

    first = client.post("/customer/orders", headers=HEADERS, json=_body())
    second = client.post("/customer/orders", headers=HEADERS, json=_body())

    assert first.status_code == second.status_code == 202
    assert first.json()["orderId"] == second.json()["orderId"]

    assert len(producer.sent) == 2
    message_ids = {sent["envelope"].message_id for sent in producer.sent}
    assert message_ids == {message_id_from_idempotency_key(IDEMPOTENCY_KEY)}
    assert {sent["key"] for sent in producer.sent} == {first.json()["orderId"]}


def test_missing_idempotency_key_is_bad_request(
    install_runtime: Callable[..., None],
) -> None:
    producer = FakeProducer()
    install_runtime(core=FakeCore(), producer=producer)
    headers = {key: value for key, value in HEADERS.items() if key != "Idempotency-Key"}

    response = TestClient(app).post(
        "/customer/orders", headers=headers, json=_body()
    )

    assert response.status_code == 400
    assert response.json()["title"] == "Bad Request"
    assert producer.sent == []


def test_invalid_idempotency_key_is_bad_request(
    install_runtime: Callable[..., None],
) -> None:
    producer = FakeProducer()
    install_runtime(core=FakeCore(), producer=producer)

    response = TestClient(app).post(
        "/customer/orders",
        headers={**HEADERS, "Idempotency-Key": "not-a-uuid"},
        json=_body(),
    )

    assert response.status_code == 400
    assert producer.sent == []


def test_client_supplied_price_and_seller_are_rejected(
    install_runtime: Callable[..., None],
) -> None:
    producer = FakeProducer()
    install_runtime(core=FakeCore(), producer=producer)

    response = TestClient(app).post(
        "/customer/orders",
        headers=HEADERS,
        json=_body(
            items=[
                {
                    "productId": PRODUCT_ID,
                    "quantity": 2,
                    "unitPrice": "1.00",
                    "sellerId": SELLER_ID,
                }
            ]
        ),
    )

    assert response.status_code == 422
    assert producer.sent == []


def test_empty_items_are_rejected(
    install_runtime: Callable[..., None],
) -> None:
    producer = FakeProducer()
    install_runtime(core=FakeCore(), producer=producer)

    response = TestClient(app).post(
        "/customer/orders", headers=HEADERS, json=_body(items=[])
    )

    assert response.status_code == 422
    assert producer.sent == []


def test_duplicate_product_ids_are_merged(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore({PRODUCT_ID: _catalog_item(PRODUCT_ID)})
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)

    response = TestClient(app).post(
        "/customer/orders",
        headers=HEADERS,
        json=_body(
            items=[
                {"productId": PRODUCT_ID, "quantity": 2},
                {"productId": PRODUCT_ID, "quantity": 3},
            ]
        ),
    )

    assert response.status_code == 202
    assert len(producer.sent) == 1
    assert producer.sent[0]["envelope"].payload["items"] == [
        {"productId": PRODUCT_ID, "quantity": 5}
    ]
    # The catalog is read once per unique product.
    assert [call["product_id"] for call in core.calls] == [PRODUCT_ID]


def test_merged_quantity_above_limit_is_rejected(
    install_runtime: Callable[..., None],
) -> None:
    producer = FakeProducer()
    install_runtime(core=FakeCore(), producer=producer)

    response = TestClient(app).post(
        "/customer/orders",
        headers=HEADERS,
        json=_body(
            items=[
                {"productId": PRODUCT_ID, "quantity": 600},
                {"productId": PRODUCT_ID, "quantity": 600},
            ]
        ),
    )

    assert response.status_code == 422
    assert producer.sent == []


def test_unknown_product_is_not_found(
    install_runtime: Callable[..., None],
) -> None:
    producer = FakeProducer()
    core = FakeCore(
        errors={PRODUCT_ID: ProblemError(404, "Not Found", detail="product not found")}
    )
    install_runtime(core=core, producer=producer)

    response = TestClient(app).post(
        "/customer/orders", headers=HEADERS, json=_body()
    )

    assert response.status_code == 404
    assert producer.sent == []


def test_insufficient_stock_is_conflict(
    install_runtime: Callable[..., None],
) -> None:
    producer = FakeProducer()
    core = FakeCore(
        {PRODUCT_ID: _catalog_item(PRODUCT_ID, available_quantity=1)}
    )
    install_runtime(core=core, producer=producer)

    response = TestClient(app).post(
        "/customer/orders", headers=HEADERS, json=_body()
    )

    assert response.status_code == 409
    assert producer.sent == []


def test_mixed_currencies_are_conflict(
    install_runtime: Callable[..., None],
) -> None:
    producer = FakeProducer()
    core = FakeCore(
        {
            PRODUCT_ID: _catalog_item(PRODUCT_ID, currency="RUB"),
            PRODUCT_ID_2: _catalog_item(PRODUCT_ID_2, currency="USD"),
        }
    )
    install_runtime(core=core, producer=producer)

    response = TestClient(app).post(
        "/customer/orders",
        headers=HEADERS,
        json=_body(
            items=[
                {"productId": PRODUCT_ID, "quantity": 1},
                {"productId": PRODUCT_ID_2, "quantity": 1},
            ]
        ),
    )

    assert response.status_code == 409
    assert producer.sent == []


@pytest.mark.parametrize(
    ("upstream_status", "expected_status"),
    [(500, 503), (504, 504)],
)
def test_core_failures_are_mapped(
    install_runtime: Callable[..., None],
    upstream_status: int,
    expected_status: int,
) -> None:
    producer = FakeProducer()
    core = FakeCore(
        errors={
            PRODUCT_ID: ProblemError(
                upstream_status, "Upstream error", detail="core failed"
            )
        }
    )
    install_runtime(core=core, producer=producer)

    response = TestClient(app).post(
        "/customer/orders", headers=HEADERS, json=_body()
    )

    assert response.status_code == expected_status
    assert producer.sent == []


def test_publish_failure_is_service_unavailable(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore({PRODUCT_ID: _catalog_item(PRODUCT_ID)})
    producer = FakeProducer(error=RuntimeError("kafka is down"))
    install_runtime(core=core, producer=producer)

    response = TestClient(app).post(
        "/customer/orders", headers=HEADERS, json=_body()
    )

    assert response.status_code == 503
    assert producer.sent == []


def test_missing_capability_is_forbidden(
    install_runtime: Callable[..., None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    producer = FakeProducer()
    install_runtime(core=FakeCore(), producer=producer)
    monkeypatch.setattr(
        app.state.manifest,
        "capabilities",
        ["catalog.product.read", "orders.order.read.own"],
    )

    response = TestClient(app).post(
        "/customer/orders", headers=HEADERS, json=_body()
    )

    assert response.status_code == 403
    assert producer.sent == []


# --- identity ---------------------------------------------------------------


def test_missing_identity_headers_is_unauthorized(
    install_runtime: Callable[..., None],
) -> None:
    """No ``X-User-Id``/``X-User-Role`` -> 401, nothing is published."""
    producer = FakeProducer()
    install_runtime(
        core=FakeCore({PRODUCT_ID: _catalog_item(PRODUCT_ID)}), producer=producer
    )
    headers = {
        key: value for key, value in HEADERS.items() if not key.startswith("X-User-")
    }

    response = TestClient(app).post("/customer/orders", headers=headers, json=_body())

    assert response.status_code == 401
    assert response.json()["title"] == "Unauthorized"
    assert producer.sent == []


def test_missing_role_header_is_unauthorized(
    install_runtime: Callable[..., None],
) -> None:
    producer = FakeProducer()
    install_runtime(
        core=FakeCore({PRODUCT_ID: _catalog_item(PRODUCT_ID)}), producer=producer
    )
    headers = {key: value for key, value in HEADERS.items() if key != "X-User-Role"}

    response = TestClient(app).post("/customer/orders", headers=headers, json=_body())

    assert response.status_code == 401
    assert producer.sent == []


def test_seller_role_is_forbidden_for_customer_bff(
    install_runtime: Callable[..., None],
) -> None:
    """The manifest declares ``role: customer``; a seller gets 403."""
    producer = FakeProducer()
    install_runtime(
        core=FakeCore({PRODUCT_ID: _catalog_item(PRODUCT_ID)}), producer=producer
    )

    response = TestClient(app).post(
        "/customer/orders",
        headers={**HEADERS, "X-User-Role": "seller"},
        json=_body(),
    )

    assert response.status_code == 403
    assert "seller" in response.json()["detail"]
    assert producer.sent == []


def test_unknown_role_is_unauthorized(
    install_runtime: Callable[..., None],
) -> None:
    producer = FakeProducer()
    install_runtime(core=FakeCore(), producer=producer)

    response = TestClient(app).post(
        "/customer/orders",
        headers={**HEADERS, "X-User-Role": "admin"},
        json=_body(),
    )

    assert response.status_code == 401
    assert producer.sent == []


def test_malformed_user_id_is_unauthorized(
    install_runtime: Callable[..., None],
) -> None:
    producer = FakeProducer()
    install_runtime(core=FakeCore(), producer=producer)

    response = TestClient(app).post(
        "/customer/orders",
        headers={**HEADERS, "X-User-Id": "not-a-uuid"},
        json=_body(),
    )

    assert response.status_code == 401
    assert producer.sent == []


def test_customer_id_in_body_is_rejected(
    install_runtime: Callable[..., None],
) -> None:
    """``customerId`` comes from the gateway header only; the body forbids it."""
    producer = FakeProducer()
    install_runtime(
        core=FakeCore({PRODUCT_ID: _catalog_item(PRODUCT_ID)}), producer=producer
    )

    response = TestClient(app).post(
        "/customer/orders",
        headers=HEADERS,
        json=_body(customerId=str(uuid4())),
    )

    assert response.status_code == 422  # extra="forbid"
    assert producer.sent == []


# --- manifest ---------------------------------------------------------------


def test_manifest_declares_order_create_capability() -> None:
    manifest = app.state.manifest
    assert "orders.order.create" in manifest.capabilities
    assert not any(
        capability.startswith("cart.") for capability in manifest.capabilities
    )
    assert [binding.topic for binding in manifest.kafka.produces] == [
        "orders.commands.create.v1"
    ]


# --- idempotency -----------------------------------------------------------


def test_different_idempotency_keys_produce_different_order_ids(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore({PRODUCT_ID: _catalog_item(PRODUCT_ID)})
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)
    client = TestClient(app)
    second_key = "00000000-0000-4000-8000-000000000002"

    first = client.post("/customer/orders", headers=HEADERS, json=_body())
    second = client.post(
        "/customer/orders",
        headers={**HEADERS, "Idempotency-Key": second_key},
        json=_body(),
    )

    assert first.status_code == second.status_code == 202
    assert first.json()["orderId"] != second.json()["orderId"]
    assert len(producer.sent) == 2
    assert {sent["envelope"].message_id for sent in producer.sent} == {
        message_id_from_idempotency_key(IDEMPOTENCY_KEY),
        message_id_from_idempotency_key(second_key),
    }
    assert {sent["key"] for sent in producer.sent} == {
        first.json()["orderId"],
        second.json()["orderId"],
    }


@pytest.mark.parametrize(
    ("raw_key", "canonical_key"),
    [
        # UUID(raw) is case-insensitive: upper-case hex parses to the same UUID.
        (
            "ABCDEFAB-1234-4ABC-9DEF-ABCDEFABCDEF",
            "abcdefab-1234-4abc-9def-abcdefabcdef",
        ),
        # Hex without hyphens also parses to the same UUID...
        (
            "abcdefab12344abc9defabcdefabcdef",
            "abcdefab-1234-4abc-9def-abcdefabcdef",
        ),
        # ...and so do braced forms. All three therefore map to one orderId.
        (
            "{abcdefab-1234-4abc-9def-abcdefabcdef}",
            "abcdefab-1234-4abc-9def-abcdefabcdef",
        ),
    ],
)
def test_idempotency_key_is_normalized_by_uuid(
    raw_key: str,
    canonical_key: str,
    install_runtime: Callable[..., None],
) -> None:
    """Actual ``UUID(raw)`` behaviour: case, hyphens and braces are not significant."""
    core = FakeCore({PRODUCT_ID: _catalog_item(PRODUCT_ID)})
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)

    response = TestClient(app).post(
        "/customer/orders",
        headers={**HEADERS, "Idempotency-Key": raw_key},
        json=_body(),
    )

    assert response.status_code == 202
    expected_order_id = order_id_from_idempotency_key(
        message_id_from_idempotency_key(canonical_key)
    )
    assert response.json()["orderId"] == str(expected_order_id)
    (sent,) = producer.sent
    assert sent["envelope"].message_id == message_id_from_idempotency_key(canonical_key)


# --- tenant propagation -----------------------------------------------------


def test_tenant_id_header_is_forwarded_to_envelope(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore({PRODUCT_ID: _catalog_item(PRODUCT_ID)})
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)

    response = TestClient(app).post(
        "/customer/orders",
        headers={**HEADERS, "X-Tenant-Id": "tenant-9"},
        json=_body(),
    )

    assert response.status_code == 202
    envelope = producer.sent[0]["envelope"]
    assert envelope.tenant_id == "tenant-9"
    assert b'"tenantId":"tenant-9"' in envelope.to_bytes()


def test_missing_tenant_header_omits_tenant_id(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore({PRODUCT_ID: _catalog_item(PRODUCT_ID)})
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)

    response = TestClient(app).post("/customer/orders", headers=HEADERS, json=_body())

    assert response.status_code == 202
    envelope = producer.sent[0]["envelope"]
    # X-Tenant-Id is optional (bff-openapi.yaml); envelope.schema.json types
    # tenantId as a non-null string, so a null tenant is omitted on the wire.
    assert envelope.tenant_id is None
    assert b'"tenantId"' not in envelope.to_bytes()


def test_empty_tenant_header_is_treated_as_absent(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore({PRODUCT_ID: _catalog_item(PRODUCT_ID)})
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)

    response = TestClient(app).post(
        "/customer/orders",
        headers={**HEADERS, "X-Tenant-Id": ""},
        json=_body(),
    )

    assert response.status_code == 202
    envelope = producer.sent[0]["envelope"]
    assert envelope.tenant_id is None
    assert b'"tenantId"' not in envelope.to_bytes()


# --- no publication on validation failures -----------------------------------


@pytest.mark.parametrize(
    ("case", "expected_status"),
    [
        ("product_not_found", 404),
        ("insufficient_stock", 409),
        ("extra_price_field", 422),
    ],
)
def test_validation_failures_publish_nothing(
    case: str,
    expected_status: int,
    install_runtime: Callable[..., None],
) -> None:
    producer = FakeProducer()
    if case == "product_not_found":
        core: FakeCore = FakeCore(
            errors={
                PRODUCT_ID: ProblemError(404, "Not Found", detail="product not found")
            }
        )
        body = _body()
    elif case == "insufficient_stock":
        core = FakeCore({PRODUCT_ID: _catalog_item(PRODUCT_ID, available_quantity=1)})
        body = _body()
    else:
        core = FakeCore({PRODUCT_ID: _catalog_item(PRODUCT_ID)})
        body = _body(
            items=[{"productId": PRODUCT_ID, "quantity": 2, "unitPrice": "1.00"}]
        )
    install_runtime(core=core, producer=producer)

    response = TestClient(app).post("/customer/orders", headers=HEADERS, json=body)

    assert response.status_code == expected_status
    assert producer.sent == []


# --- PII must never reach the logs ------------------------------------------

PII_VALUES = ("+79990000000", "Тверская", "Москва", "101000")
PII_LOG_KEYS = {
    "phone",
    "street",
    "city",
    "postalCode",
    "deliveryAddress",
    "recipient",
    "name",
}


def _assert_no_pii_in_logs(entries: list[Any]) -> None:
    # Trace ids are hex/UUID strings; scanning them for the postal code could
    # false-positive on a random correlation_id, so they are excluded from the
    # free-text scan (they are asserted positively by the callers instead).
    id_keys = {"order_id", "message_id", "correlation_id"}
    safe_blob = repr(
        [{key: value for key, value in entry.items() if key not in id_keys} for entry in entries]
    )
    for value in PII_VALUES:
        assert value not in safe_blob, f"PII value {value!r} leaked into logs"
    for entry in entries:
        leaked = PII_LOG_KEYS & set(entry)
        assert not leaked, f"PII keys {sorted(leaked)} leaked into logs"


def test_successful_checkout_logs_contain_no_pii(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore({PRODUCT_ID: _catalog_item(PRODUCT_ID)})
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)

    with capture_logs() as logs:
        response = TestClient(app).post(
            "/customer/orders",
            headers={**HEADERS, "X-Tenant-Id": TENANT_ID},
            json=_body(),
        )

    assert response.status_code == 202
    _assert_no_pii_in_logs(logs)

    accepted = [entry for entry in logs if entry["event"] == "order_checkout_accepted"]
    assert len(accepted) == 1
    entry = accepted[0]
    assert entry["order_id"] == response.json()["orderId"]
    assert entry["message_id"] == str(message_id_from_idempotency_key(IDEMPOTENCY_KEY))
    assert entry["correlation_id"]
    assert entry["items_count"] == 1


def test_publish_failure_logs_contain_no_pii(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore({PRODUCT_ID: _catalog_item(PRODUCT_ID)})
    producer = FakeProducer(error=RuntimeError("kafka is down"))
    install_runtime(core=core, producer=producer)

    with capture_logs() as logs:
        response = TestClient(app).post(
            "/customer/orders",
            headers={**HEADERS, "X-Tenant-Id": TENANT_ID},
            json=_body(),
        )

    assert response.status_code == 503
    assert response.headers["content-type"].startswith("application/problem+json")
    _assert_no_pii_in_logs(logs)

    failed = [
        entry for entry in logs if entry["event"] == "order_create_publish_failed"
    ]
    assert len(failed) == 1
    entry = failed[0]
    assert entry["order_id"] == str(_expected_order_id())
    assert entry["message_id"] == str(message_id_from_idempotency_key(IDEMPOTENCY_KEY))
    assert entry["correlation_id"]
