"""Contract tests: seller BFF wire format vs. the public BFF OpenAPI.

Validates the ``seller_bff.schemas`` response models (what the seller BFF
actually serialises) against the checked-in ``doc/contracts/bff-openapi.yaml``
and the ship command payload against its event contract. Runs without Docker.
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
from seller_bff.schemas import (  # type: ignore[import-untyped]
    SellerOrder,
    SellerOrderItem,
    SellerOrderPage,
    ShipAccepted,
)

pytestmark = pytest.mark.contract

OPENAPI_PATH = (
    Path(__file__).resolve().parents[3]
    / "doc"
    / "contracts"
    / "bff-openapi.yaml"
)
EVENTS_DIR = Path(__file__).resolve().parents[3] / "doc" / "contracts" / "events"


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


def _seller_order() -> SellerOrder:
    return SellerOrder(
        order_id=UUID("11111111-1111-4111-8111-111111111111"),
        status="shipped",
        items=[
            SellerOrderItem(
                product_id=UUID("4f4f4f4f-4f4f-4f4f-8f4f-4f4f4f4f4f4f"),
                name="Widget",
                quantity=2,
                unit_price={"amount": "100.00", "currency": "RUB"},
                shipped=True,
            )
        ],
        created_at=datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
        shipped_at=datetime(2026, 1, 2, 9, 30, tzinfo=UTC),
        delivered_at=None,
        version=2,
    )


def test_seller_order_matches_public_openapi(
    components: dict[str, Any],
) -> None:
    payload = _seller_order().model_dump(by_alias=True, mode="json")
    schema = _schema("SellerOrder", components)

    jsonschema.validate(instance=payload, schema=schema)

    # Exact key set: nothing extra (additionalProperties: false) and nothing
    # undeclared; ``required`` is a subset of what the model serialises.
    assert set(payload) == set(schema["properties"])
    assert set(schema["required"]) <= set(payload)
    # ``shippedAt``/``deliveredAt`` are optional (nullable) in the schema,
    # but the pydantic model always serialises them — FastAPI with
    # ``response_model`` does the same — so they are part of ``properties``.
    assert set(payload) - set(schema["required"]) == {"shippedAt", "deliveredAt"}

    item = payload["items"][0]
    assert set(item) == set(_schema("SellerOrderItem", components)["required"])
    assert set(item["unitPrice"]) == set(_schema("Money", components)["required"])


def test_seller_order_page_matches_public_openapi(
    components: dict[str, Any],
) -> None:
    payload = SellerOrderPage(
        items=[_seller_order()],
        page=1,
        page_size=20,
        total=1,
    ).model_dump(by_alias=True, mode="json")

    page_schema = _schema("SellerOrderPage", components)
    jsonschema.validate(instance=payload, schema=page_schema)

    assert set(payload) == set(page_schema["required"])

    order = payload["items"][0]
    order_schema = _schema("SellerOrder", components)
    assert set(order) == set(order_schema["properties"])
    assert set(order["items"][0]) == set(
        _schema("SellerOrderItem", components)["required"]
    )
    assert set(order["items"][0]["unitPrice"]) == set(
        _schema("Money", components)["required"]
    )


def test_ship_accepted_matches_public_openapi(
    components: dict[str, Any],
) -> None:
    order_id = UUID("22222222-2222-4222-8222-222222222222")
    payload = ShipAccepted(
        order_id=order_id,
        status_url=f"/seller/orders/{order_id}",
    ).model_dump(by_alias=True, mode="json")

    schema = _schema("ShipAccepted", components)
    jsonschema.validate(instance=payload, schema=schema)

    assert set(payload) == set(schema["required"])


def test_ship_command_payload_matches_event_contract() -> None:
    schema = json.loads(
        (EVENTS_DIR / "orders.commands.ship.v1.schema.json").read_text(
            encoding="utf-8"
        )
    )
    payload = {
        "orderId": str(UUID("33333333-3333-4333-8333-333333333333")),
        "sellerId": str(UUID("5f5f5f5f-5f5f-4f5f-8f5f-5f5f5f5f5f5f")),
    }

    jsonschema.validate(instance=payload, schema=schema)
    assert set(payload) == set(schema["required"])

    # Reject an extra field: additionalProperties: false.
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(instance={**payload, "extra": "1"}, schema=schema)

    # Reject a missing sellerId.
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(instance={"orderId": payload["orderId"]}, schema=schema)
