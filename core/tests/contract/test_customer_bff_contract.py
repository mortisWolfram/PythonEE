"""Contract tests: customer BFF wire format vs. the public BFF OpenAPI.

Validates the ``customer_bff.schemas`` response models (what the customer BFF
actually serialises) and the realtime status payload against the checked-in
contracts. Runs without Docker.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import jsonschema  # type: ignore[import-untyped]
import pytest
import yaml  # type: ignore[import-untyped]
from customer_bff.schemas import (  # type: ignore[import-untyped]
    Address,
    Money,
    Order,
    OrderAccepted,
    OrderItem,
    OrderStatusChangedPayload,
    OrderStatusEvent,
    Recipient,
)
from referencing import Registry, Resource

pytestmark = pytest.mark.contract

OPENAPI_PATH = (
    Path(__file__).resolve().parents[3]
    / "doc"
    / "contracts"
    / "bff-openapi.yaml"
)
EVENTS_DIR = Path(__file__).resolve().parents[3] / "doc" / "contracts" / "events"
COMMON_URI = "https://python-ee.local/contracts/events/common.schema.json"

ORDER_ID = UUID("6f6f6f6f-6f6f-4f6f-8f6f-6f6f6f6f6f6f")
CUSTOMER_ID = UUID("22222222-2222-4222-8222-222222222222")
SELLER_ID = UUID("11111111-1111-4111-8111-111111111111")
PRODUCT_ID = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaa01")


def _resolve(node: Any, components: dict[str, Any]) -> Any:
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str):
            return _resolve(components[ref.rsplit("/", 1)[-1]], components)
        return {key: _resolve(value, components) for key, value in node.items()}
    if isinstance(node, list):
        return [_resolve(item, components) for item in node]
    return node


def _schema(name: str, components: dict[str, Any]) -> dict[str, Any]:
    resolved = _resolve({"$ref": f"#/components/schemas/{name}"}, components)
    assert isinstance(resolved, dict)
    return resolved


@pytest.fixture(scope="module")
def components() -> dict[str, Any]:
    document = yaml.safe_load(OPENAPI_PATH.read_text(encoding="utf-8"))
    schemas: dict[str, Any] = document["components"]["schemas"]
    return schemas


def _money(value: str = "100.00") -> Money:
    return Money(amount=value, currency="RUB")


def _address() -> Address:
    return Address(
        country="RU",
        city="Москва",
        street="Тверская",
        building="1",
        apartment="10",
        postal_code="101000",
    )


def _recipient() -> Recipient:
    return Recipient(name="Иван Иванов", phone="+79990000000")


def _order() -> Order:
    return Order(
        order_id=ORDER_ID,
        customer_id=CUSTOMER_ID,
        status="shipped",
        items=[
            OrderItem(
                product_id=PRODUCT_ID,
                seller_id=SELLER_ID,
                name="Widget",
                quantity=2,
                unit_price=_money(),
                shipped=True,
            )
        ],
        total_amount=_money("200.00"),
        delivery_address=_address(),
        recipient=_recipient(),
        created_at=datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
        shipped_at=datetime(2026, 1, 2, 9, 30, tzinfo=UTC),
        delivered_at=None,
        version=2,
    )


def test_order_matches_public_openapi(components: dict[str, Any]) -> None:
    payload = _order().model_dump(by_alias=True, mode="json")
    schema = _schema("Order", components)

    jsonschema.validate(instance=payload, schema=schema)

    assert set(payload) == set(schema["properties"])
    assert set(schema["required"]) <= set(payload)
    # ``shippedAt``/``deliveredAt`` are optional (nullable) but the model
    # always serialises them, exactly like FastAPI ``response_model`` does.
    assert set(payload) - set(schema["required"]) == {"shippedAt", "deliveredAt"}

    item = payload["items"][0]
    assert set(item) == set(_schema("OrderItem", components)["required"])
    assert set(item["unitPrice"]) == set(_schema("Money", components)["required"])
    assert set(payload["deliveryAddress"]) == set(
        _schema("Address", components)["properties"]
    )
    assert set(_schema("Address", components)["required"]) <= set(
        payload["deliveryAddress"]
    )
    assert set(payload["recipient"]) == set(
        _schema("Recipient", components)["required"]
    )


def test_order_accepted_matches_public_openapi(
    components: dict[str, Any],
) -> None:
    payload = OrderAccepted(
        order_id=ORDER_ID,
        status_url=f"/customer/orders/{ORDER_ID}",
    ).model_dump(by_alias=True, mode="json")

    schema = _schema("OrderAccepted", components)
    jsonschema.validate(instance=payload, schema=schema)

    assert set(payload) == set(schema["required"])
    assert payload["status"] == "new"


def test_status_event_matches_public_openapi(
    components: dict[str, Any],
) -> None:
    schema = _schema("OrderStatusEvent", components)

    with_from = OrderStatusEvent(
        order_id=ORDER_ID,
        status="delivered",
        from_status="shipped",
        changed_at=datetime(2026, 1, 3, 10, 0, tzinfo=UTC),
        version=3,
    ).model_dump(by_alias=True, mode="json")
    jsonschema.validate(instance=with_from, schema=schema)
    assert set(with_from) == set(schema["properties"])
    assert set(schema["required"]) <= set(with_from)
    assert set(with_from) - set(schema["required"]) == {"fromStatus"}

    # The snapshot frame has no ``fromStatus`` at all.
    snapshot = OrderStatusEvent(
        order_id=ORDER_ID,
        status="new",
        changed_at=datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
        version=1,
    ).model_dump(by_alias=True, mode="json", exclude_none=True)
    jsonschema.validate(instance=snapshot, schema=schema)
    assert "fromStatus" not in snapshot


def test_status_event_matches_event_schema() -> None:
    schema = json.loads(
        (EVENTS_DIR / "orders.events.order-status-changed.v1.schema.json").read_text(
            encoding="utf-8"
        )
    )
    common = json.loads(
        (EVENTS_DIR / "common.schema.json").read_text(encoding="utf-8")
    )
    registry = Registry().with_resource(COMMON_URI, Resource.from_contents(common))
    validator = jsonschema.Draft202012Validator(schema, registry=registry)

    payload = OrderStatusChangedPayload(
        order_id=ORDER_ID,
        from_status="shipped",
        to_status="delivered",
        changed_at=datetime(2026, 1, 3, 10, 0, tzinfo=UTC),
        changed_by={"role": "courier", "id": "33333333-3333-4333-8333-333333333333"},
        reason="delivery_completed",
        version=3,
    ).model_dump(by_alias=True, mode="json", exclude_none=True)

    validator.validate(payload)
    assert set(payload) == {
        "orderId",
        "fromStatus",
        "toStatus",
        "changedAt",
        "changedBy",
        "reason",
        "version",
    }

    # ``additionalProperties: false`` and required fields are enforced.
    with pytest.raises(jsonschema.ValidationError):
        validator.validate({**payload, "extra": "1"})
    with pytest.raises(jsonschema.ValidationError):
        validator.validate(
            {key: value for key, value in payload.items() if key != "toStatus"}
        )
