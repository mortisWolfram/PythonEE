"""Contract tests: courier BFF wire format vs. the public BFF OpenAPI.

Validates the ``courier_bff.schemas`` response models (what the courier BFF
actually serialises) and the ``delivery.commands.mark-delivered`` payload
against the checked-in contracts. Runs without Docker.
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
from courier_bff.schemas import (  # type: ignore[import-untyped]
    Address,
    Delivery,
    DeliveryAccepted,
    DeliveryOrderItem,
    DeliveryOrderSummary,
    DeliveryPage,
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

DELIVERY_ID = UUID("7f7f7f7f-7f7f-4f7f-8f7f-7f7f7f7f7f7f")
ORDER_ID = UUID("6f6f6f6f-6f6f-4f6f-8f6f-6f6f6f6f6f6f")
COURIER_ID = UUID("33333333-3333-4333-8333-333333333333")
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


def _delivery() -> Delivery:
    return Delivery(
        delivery_id=DELIVERY_ID,
        order_id=ORDER_ID,
        courier_id=COURIER_ID,
        status="assigned",
        address=Address(
            country="RU",
            city="Москва",
            street="Тверская",
            building="1",
            apartment="10",
            postal_code="101000",
        ),
        recipient=Recipient(name="Иван Иванов", phone="+79990000000"),
        order_summary=DeliveryOrderSummary(
            items_count=1,
            items=[
                DeliveryOrderItem(
                    product_id=PRODUCT_ID,
                    name="Widget",
                    quantity=2,
                )
            ],
        ),
        assigned_at=datetime(2026, 1, 2, 10, 0, tzinfo=UTC),
        delivered_at=None,
        version=2,
    )


def test_delivery_matches_public_openapi(components: dict[str, Any]) -> None:
    payload = _delivery().model_dump(by_alias=True, mode="json")
    schema = _schema("Delivery", components)

    jsonschema.validate(instance=payload, schema=schema)

    assert set(payload) == set(schema["properties"])
    assert set(schema["required"]) <= set(payload)
    assert set(payload) - set(schema["required"]) == {"assignedAt", "deliveredAt"}

    summary = payload["orderSummary"]
    assert set(summary) == set(
        _schema("DeliveryOrderSummary", components)["required"]
    )
    assert set(summary["items"][0]) == set(
        _schema("DeliveryOrderItem", components)["required"]
    )
    assert set(payload["address"]) == set(
        _schema("Address", components)["properties"]
    )
    assert set(_schema("Address", components)["required"]) <= set(payload["address"])
    assert set(payload["recipient"]) == set(
        _schema("Recipient", components)["required"]
    )


def test_delivery_page_matches_public_openapi(
    components: dict[str, Any],
) -> None:
    payload = DeliveryPage(
        items=[_delivery()],
        page=1,
        page_size=20,
        total=1,
    ).model_dump(by_alias=True, mode="json")

    page_schema = _schema("DeliveryPage", components)
    jsonschema.validate(instance=payload, schema=page_schema)
    assert set(payload) == set(page_schema["required"])

    delivery_schema = _schema("Delivery", components)
    delivery = payload["items"][0]
    assert set(delivery) == set(delivery_schema["properties"])


def test_delivery_accepted_matches_public_openapi(
    components: dict[str, Any],
) -> None:
    payload = DeliveryAccepted(
        delivery_id=DELIVERY_ID,
        status_url=f"/courier/deliveries/{DELIVERY_ID}",
    ).model_dump(by_alias=True, mode="json")

    schema = _schema("DeliveryAccepted", components)
    jsonschema.validate(instance=payload, schema=schema)

    assert set(payload) == set(schema["required"])


def test_mark_delivered_payload_matches_event_contract() -> None:
    schema = json.loads(
        (EVENTS_DIR / "delivery.commands.mark-delivered.v1.schema.json").read_text(
            encoding="utf-8"
        )
    )
    common = json.loads(
        (EVENTS_DIR / "common.schema.json").read_text(encoding="utf-8")
    )
    registry = Registry().with_resource(COMMON_URI, Resource.from_contents(common))
    validator = jsonschema.Draft202012Validator(schema, registry=registry)

    # Exactly what ``POST /courier/deliveries/{id}/delivered`` publishes.
    payload = {
        "deliveryId": str(DELIVERY_ID),
        "courierId": str(COURIER_ID),
    }

    validator.validate(payload)
    assert set(payload) == set(schema["required"])

    with pytest.raises(jsonschema.ValidationError):
        validator.validate({**payload, "extra": "1"})
    with pytest.raises(jsonschema.ValidationError):
        validator.validate({"deliveryId": payload["deliveryId"]})
