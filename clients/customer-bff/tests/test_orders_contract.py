"""Contract tests for the published ``orders.commands.create.v1`` payload.

The payload published by ``POST /customer/orders`` must validate against the
checked-in JSON Schema (Draft 2020-12). ``common.schema.json`` is injected
through a ``referencing.Registry``, following the pattern from
``core/tests/unit/modules/orders/test_outbox_mapper.py``.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import uuid4

import jsonschema
import pytest
import yaml
from fastapi.testclient import TestClient
from referencing import Registry, Resource
from test_customer_orders import (
    HEADERS,
    PRODUCT_ID,
    SELLER_ID,
    FakeCore,
    FakeProducer,
    _body,
    _catalog_item,
)

from customer_bff.main import app

EVENTS_DIR = Path(__file__).resolve().parents[3] / "doc" / "contracts" / "events"
COMMON_URI = "https://python-ee.local/contracts/events/common.schema.json"


def _load_schema(name: str) -> dict[str, Any]:
    return json.loads((EVENTS_DIR / name).read_text(encoding="utf-8"))


def _command_validator() -> jsonschema.Draft202012Validator:
    schema = _load_schema("orders.commands.create.v1.schema.json")
    common = _load_schema("common.schema.json")
    registry = Registry().with_resource(COMMON_URI, Resource.from_contents(common))
    return jsonschema.Draft202012Validator(schema, registry=registry)


@pytest.fixture
def install_runtime(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    def install(
        *, core: FakeCore | None = None, producer: FakeProducer | None = None
    ) -> None:
        monkeypatch.setattr(app.state, "core", core, raising=False)
        monkeypatch.setattr(app.state, "producer", producer, raising=False)

    return install


def test_happy_path_payload_matches_command_contract(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore({PRODUCT_ID: _catalog_item(PRODUCT_ID)})
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)

    response = TestClient(app).post(
        "/customer/orders",
        headers={**HEADERS, "X-Tenant-Id": "tenant-1"},
        json=_body(comment="Позвонить за час"),
    )

    assert response.status_code == 202
    assert len(producer.sent) == 1
    envelope = producer.sent[0]["envelope"]
    payload = envelope.payload

    _command_validator().validate(payload)

    # The whole wire envelope must satisfy envelope.schema.json as well.
    envelope_wire = envelope.model_dump(mode="json", by_alias=True, exclude_none=True)
    jsonschema.Draft202012Validator(_load_schema("envelope.schema.json")).validate(
        envelope_wire
    )

    # The command never carries price/seller/name: only productId + quantity.
    assert set(payload) == {
        "orderId",
        "customerId",
        "items",
        "deliveryAddress",
        "recipient",
        "comment",
    }
    assert payload["comment"] == "Позвонить за час"
    assert set(payload["items"][0]) == {"productId", "quantity"}


def test_schema_rejects_client_supplied_price_and_seller(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore({PRODUCT_ID: _catalog_item(PRODUCT_ID)})
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)

    response = TestClient(app).post(
        "/customer/orders", headers=HEADERS, json=_body()
    )

    assert response.status_code == 202
    payload = dict(producer.sent[0]["envelope"].payload)

    # additionalProperties: false must reject a client price at top level...
    with pytest.raises(jsonschema.ValidationError):
        _command_validator().validate({**payload, "unitPrice": "1.00"})

    # ...and inside an item.
    items = [dict(payload["items"][0], sellerId=SELLER_ID, unitPrice="1.00")]
    with pytest.raises(jsonschema.ValidationError):
        _command_validator().validate({**payload, "items": items})


def test_api_rejects_price_and_seller_without_publishing(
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


@pytest.mark.parametrize("comment_in_body", ["absent", "explicit-null"])
def test_comment_none_is_omitted_from_payload(
    comment_in_body: str,
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore({PRODUCT_ID: _catalog_item(PRODUCT_ID)})
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)

    body = _body() if comment_in_body == "absent" else _body(comment=None)
    response = TestClient(app).post("/customer/orders", headers=HEADERS, json=body)

    assert response.status_code == 202
    payload = producer.sent[0]["envelope"].payload
    assert "comment" not in payload  # omitted, not serialized as null
    _command_validator().validate(payload)


@pytest.mark.parametrize("apartment_in_body", ["absent", "explicit-null"])
def test_apartment_none_is_omitted_from_delivery_address(
    apartment_in_body: str,
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore({PRODUCT_ID: _catalog_item(PRODUCT_ID)})
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)

    body = _body()
    if apartment_in_body == "absent":
        body["deliveryAddress"].pop("apartment", None)
    else:
        body["deliveryAddress"]["apartment"] = None
    response = TestClient(app).post("/customer/orders", headers=HEADERS, json=body)

    assert response.status_code == 202
    payload = producer.sent[0]["envelope"].payload
    assert "apartment" not in payload["deliveryAddress"]  # omitted, not null
    _command_validator().validate(payload)


def test_100_items_are_accepted(
    install_runtime: Callable[..., None],
) -> None:
    product_ids = [str(uuid4()) for _ in range(100)]
    core = FakeCore({product_id: _catalog_item(product_id) for product_id in product_ids})
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)

    response = TestClient(app).post(
        "/customer/orders",
        headers=HEADERS,
        json=_body(
            items=[{"productId": product_id, "quantity": 1} for product_id in product_ids]
        ),
    )

    assert response.status_code == 202
    payload = producer.sent[0]["envelope"].payload
    assert len(payload["items"]) == 100
    # maxItems: 100 is the inclusive upper bound of the contract.
    _command_validator().validate(payload)


def test_101_items_are_rejected_without_publishing(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore()
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)

    response = TestClient(app).post(
        "/customer/orders",
        headers=HEADERS,
        json=_body(
            items=[
                {"productId": str(uuid4()), "quantity": 1} for _ in range(101)
            ]
        ),
    )

    assert response.status_code == 422
    assert producer.sent == []
    assert core.calls == []


# ---------------------------------------------------------------------------
# OpenAPI-driven validation (doc/contracts/bff-openapi.yaml)
# ---------------------------------------------------------------------------

OPENAPI_PATH = (
    Path(__file__).resolve().parents[3] / "doc" / "contracts" / "bff-openapi.yaml"
)


def _openapi_document() -> dict[str, Any]:
    return yaml.safe_load(OPENAPI_PATH.read_text(encoding="utf-8"))


def _openapi_validator(schema_name: str) -> jsonschema.Draft202012Validator:
    """Build a JSON Schema validator for one ``components.schemas`` entry.

    OpenAPI 3.1 schema objects are plain JSON Schema 2020-12, so the whole
    ``components`` section is attached as the resolution root and the local
    ``#/components/schemas/...`` refs resolve against it.
    """
    document = _openapi_document()
    root: dict[str, Any] = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "components": document["components"],
        "$ref": f"#/components/schemas/{schema_name}",
    }
    return jsonschema.Draft202012Validator(root)


def test_order_accepted_response_matches_openapi(
    install_runtime: Callable[..., None],
) -> None:
    core = FakeCore({PRODUCT_ID: _catalog_item(PRODUCT_ID)})
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)

    response = TestClient(app).post(
        "/customer/orders", headers=HEADERS, json=_body(comment="Позвонить за час")
    )

    assert response.status_code == 202
    body = response.json()
    _openapi_validator("OrderAccepted").validate(body)
    assert body["status"] == "new"
    assert body["statusUrl"] == f"/customer/orders/{body['orderId']}"


def test_request_body_matches_openapi_create_order_request(
    install_runtime: Callable[..., None],
) -> None:
    """The exact body the contract allows is also accepted by the BFF."""
    body = _body(comment="Позвонить за час")
    _openapi_validator("CreateOrderRequest").validate(body)

    core = FakeCore({PRODUCT_ID: _catalog_item(PRODUCT_ID)})
    producer = FakeProducer()
    install_runtime(core=core, producer=producer)

    response = TestClient(app).post("/customer/orders", headers=HEADERS, json=body)

    assert response.status_code == 202
    # The contract-legal body is also the body the BFF actually publishes.
    assert [sent["topic"] for sent in producer.sent] == ["orders.commands.create.v1"]


def test_openapi_request_forbids_customer_id_in_body() -> None:
    """``customerId`` is not part of the contract (extra=forbid)."""
    with pytest.raises(jsonschema.ValidationError):
        _openapi_validator("CreateOrderRequest").validate(
            {**_body(), "customerId": str(uuid4())}
        )


def test_openapi_order_accepted_is_strict() -> None:
    validator = _openapi_validator("OrderAccepted")
    base = {
        "orderId": str(uuid4()),
        "status": "new",
        "statusUrl": "/customer/orders/6f6f6f6f-6f6f-4f6f-8f6f-6f6f6f6f6f6f",
    }
    validator.validate(base)

    with pytest.raises(jsonschema.ValidationError):
        validator.validate({**base, "status": "accepted"})  # status is const: new

    with pytest.raises(jsonschema.ValidationError):
        validator.validate({**base, "unexpected": True})  # additionalProperties


def test_openapi_documents_both_400_and_422_for_idempotency_key() -> None:
    """Documented statuses of POST /customer/orders.

    The BFF answers ``400`` when ``Idempotency-Key`` is absent; the spec text
    of Phase 3 mentions ``422``. Both are declared in the OpenAPI contract, so
    this pins the *documented* behaviour without changing production code.
    """
    operation = _openapi_document()["paths"]["/customer/orders"]["post"]
    assert "400" in operation["responses"]
    assert "422" in operation["responses"]
