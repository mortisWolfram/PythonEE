"""Contract tests for the delivery module.

Covers the two outbound event payloads, the inbound mark-delivered command,
the order-placed adapter's projection of a full orders event, and the read
API response shapes against ``bff-openapi.yaml``. Runs without Docker.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import jsonschema
import pytest
import yaml
from pydantic import ValidationError

from modules.delivery.application.outbox import (
    DELIVERY_ASSIGNED_TOPIC,
    DELIVERY_COMPLETED_TOPIC,
    PRODUCER_NAME,
    to_outbox,
    topic_for_event,
)
from modules.delivery.application.queries import DeliveryPage
from modules.delivery.domain.entities import Delivery
from modules.delivery.domain.events import DeliveryAssigned, DeliveryCompleted
from modules.delivery.domain.value_objects import (
    Address,
    AssignmentMode,
    CourierId,
    DeliveryItem,
    OrderId,
    Recipient,
)
from modules.delivery.presentation.dto import (
    MarkDeliveredPayloadDTO,
    OrderPlacedPayloadDTO,
)
from modules.delivery.presentation.read_dto import DeliveryDTO, DeliveryPageDTO

pytestmark = pytest.mark.contract

OPENAPI_PATH = (
    Path(__file__).resolve().parents[3]
    / "doc"
    / "contracts"
    / "bff-openapi.yaml"
)
EVENTS_DIR = Path(__file__).resolve().parents[3] / "doc" / "contracts" / "events"

BASE = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


# ---------------------------------------------------------------------------
# OpenAPI helpers (same shape as the seller BFF contract test)
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------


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


def _delivery() -> Delivery:
    delivery = Delivery.create(
        order_id=OrderId(uuid4()),
        address=_address(),
        recipient=_recipient(),
        items=[
            DeliveryItem(product_id=uuid4(), name="Widget", quantity=2),
            DeliveryItem(product_id=uuid4(), name="Gadget", quantity=1),
        ],
        tenant_id="tenant-1",
        now=BASE,
    )
    delivery.assign(
        courier_id=CourierId(uuid4()),
        mode=AssignmentMode.AUTO,
        assigned_by=None,
        now=BASE + timedelta(minutes=1),
    )
    return delivery


def _event_registry() -> Any:
    from referencing import Registry, Resource

    common: dict[str, Any] = json.loads(
        (EVENTS_DIR / "common.schema.json").read_text(encoding="utf-8")
    )
    return Registry().with_resource(
        "https://python-ee.local/contracts/events/common.schema.json",
        Resource.from_contents(common),
    )


def _event_schema(name: str) -> dict[str, Any]:
    schema: dict[str, Any] = json.loads(
        (EVENTS_DIR / name).read_text(encoding="utf-8")
    )
    return schema


# ---------------------------------------------------------------------------
# outbound events
# ---------------------------------------------------------------------------


def test_topic_mapping() -> None:
    assert (
        topic_for_event("delivery.events.delivery-assigned")
        == DELIVERY_ASSIGNED_TOPIC
        == "delivery.events.delivery-assigned.v1"
    )
    assert (
        topic_for_event("delivery.events.delivery-completed")
        == DELIVERY_COMPLETED_TOPIC
        == "delivery.events.delivery-completed.v1"
    )


def test_topic_for_unknown_event_raises() -> None:
    with pytest.raises(ValueError, match="no topic mapping"):
        topic_for_event("delivery.events.unknown")


def test_delivery_assigned_payload_matches_contract() -> None:
    delivery = _delivery()
    event = next(
        event
        for event in delivery.pull_events()
        if isinstance(event, DeliveryAssigned)
    )

    msg = to_outbox(
        event,
        aggregate_id=str(delivery.id.value),
        correlation_id=uuid4(),
        causation_id=uuid4(),
        tenant_id="tenant-1",
    )

    assert msg.event_type == "delivery.events.delivery-assigned"
    assert msg.topic == DELIVERY_ASSIGNED_TOPIC
    assert msg.payload["producer"] == PRODUCER_NAME
    assert msg.payload["version"] == 1
    assert msg.payload["tenant_id"] == "tenant-1"

    body = msg.payload["payload"]
    schema = _event_schema("delivery.events.delivery-assigned.v1.schema.json")
    jsonschema.Draft202012Validator(
        schema, registry=_event_registry()
    ).validate(body)

    assert set(body) == set(schema["required"])
    assert body["deliveryId"] == str(delivery.id.value)
    assert body["orderId"] == str(delivery.order_id.value)
    assert body["courierId"] == str(delivery.courier_id.value)
    assert "assignedAt" in body


def test_delivery_completed_payload_matches_contract() -> None:
    delivery = _delivery()
    delivery.pull_events()  # discard the assigned event
    delivery.complete(BASE + timedelta(minutes=10))
    (event,) = delivery.pull_events()
    assert isinstance(event, DeliveryCompleted)

    msg = to_outbox(
        event,
        aggregate_id=str(delivery.id.value),
        correlation_id=uuid4(),
        causation_id=uuid4(),
        tenant_id=None,
    )

    assert msg.event_type == "delivery.events.delivery-completed"
    assert msg.topic == DELIVERY_COMPLETED_TOPIC

    body = msg.payload["payload"]
    schema = _event_schema("delivery.events.delivery-completed.v1.schema.json")
    jsonschema.Draft202012Validator(
        schema, registry=_event_registry()
    ).validate(body)

    assert set(body) == set(schema["required"])
    assert body["deliveryId"] == str(delivery.id.value)
    assert body["orderId"] == str(delivery.order_id.value)
    assert body["courierId"] == str(delivery.courier_id.value)
    assert "deliveredAt" in body


# ---------------------------------------------------------------------------
# inbound commands / events
# ---------------------------------------------------------------------------


def test_mark_delivered_payload_matches_contract() -> None:
    schema = _event_schema("delivery.commands.mark-delivered.v1.schema.json")
    dto = MarkDeliveredPayloadDTO.model_validate(
        {"deliveryId": str(uuid4()), "courierId": str(uuid4())}
    )

    payload = dto.model_dump(by_alias=True, mode="json")

    jsonschema.Draft202012Validator(
        schema, registry=_event_registry()
    ).validate(payload)
    assert set(payload) == set(schema["required"])

    with pytest.raises(ValidationError):
        MarkDeliveredPayloadDTO.model_validate(
            {"deliveryId": str(uuid4()), "courierId": str(uuid4()), "extra": 1}
        )


def test_order_placed_adapter_keeps_only_courier_fields() -> None:
    product_id = uuid4()
    order_id = uuid4()
    payload = {
        "orderId": str(order_id),
        "customerId": str(uuid4()),
        "items": [
            {
                "productId": str(product_id),
                "sellerId": str(uuid4()),
                "name": "Widget",
                "quantity": 2,
                "unitPrice": {"amount": "100.00", "currency": "RUB"},
            }
        ],
        "totalAmount": {"amount": "200.00", "currency": "RUB"},
        "placedAt": BASE.isoformat(),
        "deliveryAddress": _address().to_dict(),
        "recipient": _recipient().to_dict(),
    }

    # The adapter accepts the full public event and projects it.
    dto = OrderPlacedPayloadDTO.model_validate(payload)
    (item,) = dto.items
    assert item.to_value_object().to_dict() == {
        "productId": str(product_id),
        "name": "Widget",
        "quantity": 2,
    }

    # The public order-placed contract itself still requires sellerId/price.
    order_schema = _event_schema("orders.events.order-placed.v1.schema.json")
    jsonschema.Draft202012Validator(
        order_schema, registry=_event_registry()
    ).validate(payload)


# ---------------------------------------------------------------------------
# read API shapes
# ---------------------------------------------------------------------------


def test_delivery_dto_matches_public_openapi(
    components: dict[str, Any],
) -> None:
    delivery = _delivery()

    payload = DeliveryDTO.from_delivery(delivery).model_dump(
        by_alias=True, mode="json"
    )
    schema = _schema("Delivery", components)

    jsonschema.validate(instance=payload, schema=schema)

    assert set(payload) == set(schema["properties"])
    assert set(schema["required"]) <= set(payload)
    # Optional but always serialised by the model.
    assert set(payload) - set(schema["required"]) == {"assignedAt", "deliveredAt"}

    assert set(payload["address"]) == set(
        _schema("Address", components)["properties"]
    )
    assert set(payload["recipient"]) == set(
        _schema("Recipient", components)["required"]
    )

    summary_schema = _schema("DeliveryOrderSummary", components)
    assert set(payload["orderSummary"]) == set(summary_schema["required"])
    item_schema = _schema("DeliveryOrderItem", components)
    for item in payload["orderSummary"]["items"]:
        assert set(item) == set(item_schema["required"])


def test_delivery_page_dto_matches_public_openapi(
    components: dict[str, Any],
) -> None:
    delivery = _delivery()
    payload = DeliveryPageDTO.from_page(
        DeliveryPage(
            items=[delivery],
            page=1,
            page_size=20,
            total=1,
        )
    ).model_dump(by_alias=True, mode="json")

    page_schema = _schema("DeliveryPage", components)
    jsonschema.validate(instance=payload, schema=page_schema)

    assert set(payload) == set(page_schema["required"])
    assert set(payload["items"][0]) == set(
        _schema("Delivery", components)["properties"]
    )


def test_pending_delivery_serialises_null_courier() -> None:
    """``courierId``/``assignedAt`` are nullable in the public schema."""
    delivery = Delivery.create(
        order_id=OrderId(uuid4()),
        address=_address(),
        recipient=_recipient(),
        items=[DeliveryItem(product_id=UUID(int=5), name="Widget", quantity=1)],
        now=BASE,
    )

    payload = DeliveryDTO.from_delivery(delivery).model_dump(
        by_alias=True, mode="json"
    )

    assert payload["courierId"] is None
    assert payload["assignedAt"] is None
    assert payload["deliveredAt"] is None
    assert payload["status"] == "pending_assignment"
