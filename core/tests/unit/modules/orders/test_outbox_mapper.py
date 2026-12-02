from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import jsonschema
import pytest

from modules.orders.application.outbox import (
    ORDER_PLACED_TOPIC,
    ORDER_SHIPPED_TOPIC,
    ORDER_STATUS_CHANGED_TOPIC,
    PRODUCER_NAME,
    to_outbox,
    topic_for_event,
)
from modules.orders.domain.events import (
    OrderPlaced,
    OrderPlacedItem,
    OrderShipped,
    OrderStatusChanged,
)
from modules.orders.domain.value_objects import (
    CustomerId,
    DeliveryAddress,
    Money,
    OrderId,
    OrderStatus,
    ProductId,
    ProductName,
    Recipient,
    SellerId,
)

EVENTS_DIR = Path(__file__).resolve().parents[5] / "doc" / "contracts" / "events"


def _address() -> DeliveryAddress:
    return DeliveryAddress(
        country="RU",
        city="Москва",
        street="Тверская",
        building="1",
        apartment="10",
        postal_code="101000",
    )


def _recipient() -> Recipient:
    return Recipient(name="Иван Иванов", phone="+79990000000")


def _order_placed_event() -> OrderPlaced:
    return OrderPlaced(
        event_type="orders.events.order-placed",
        occurred_at=datetime.now(UTC),
        order_id=OrderId(uuid4()),
        customer_id=CustomerId(uuid4()),
        items=(
            OrderPlacedItem(
                product_id=ProductId(uuid4()),
                seller_id=SellerId(uuid4()),
                name=ProductName("Widget"),
                quantity=2,
                unit_price=Money.of("100.00"),
            ),
        ),
        total_amount=Money.of("200.00"),
        placed_at=datetime.now(UTC),
        delivery_address=_address(),
        recipient=_recipient(),
        comment="Позвонить за час",
    )


def _order_shipped_event() -> OrderShipped:
    return OrderShipped(
        event_type="orders.events.order-shipped",
        occurred_at=datetime.now(UTC),
        order_id=OrderId(uuid4()),
        seller_id=SellerId(uuid4()),
        shipped_item_ids=(ProductId(uuid4()),),
        shipped_at=datetime.now(UTC),
        order_status=OrderStatus.SHIPPED,
    )


def _order_status_changed_event() -> OrderStatusChanged:
    return OrderStatusChanged(
        event_type="orders.events.order-status-changed",
        occurred_at=datetime.now(UTC),
        order_id=OrderId(uuid4()),
        from_status=OrderStatus.CREATED,
        to_status=OrderStatus.SHIPPED,
        changed_at=datetime.now(UTC),
        changed_by_role="seller",
        changed_by_id=uuid4(),
        reason="seller_shipped",
        version=2,
    )


def test_topic_for_known_events() -> None:
    assert topic_for_event("orders.events.order-placed") == ORDER_PLACED_TOPIC
    assert topic_for_event("orders.events.order-shipped") == ORDER_SHIPPED_TOPIC
    assert (
        topic_for_event("orders.events.order-status-changed")
        == ORDER_STATUS_CHANGED_TOPIC
    )


def test_topic_for_unknown_event_raises() -> None:
    with pytest.raises(ValueError, match="no topic mapping"):
        topic_for_event("orders.events.unknown")


def test_to_outbox_order_placed() -> None:
    event = _order_placed_event()
    command_message_id = uuid4()
    correlation_id = uuid4()

    msg = to_outbox(
        event,
        aggregate_id=str(event.order_id.value),
        correlation_id=correlation_id,
        causation_id=command_message_id,
        tenant_id="tenant-1",
    )

    assert msg.event_type == "orders.events.order-placed"
    assert msg.topic == ORDER_PLACED_TOPIC
    assert msg.aggregate_id == str(event.order_id.value)
    assert msg.published_at is None
    assert msg.attempts == 0

    payload = msg.payload
    assert payload["type"] == "orders.events.order-placed"
    assert payload["version"] == 1
    assert payload["producer"] == PRODUCER_NAME
    assert payload["tenant_id"] == "tenant-1"
    assert UUID(payload["correlation_id"]) == correlation_id
    assert UUID(payload["causation_id"]) == command_message_id
    assert UUID(payload["message_id"])  # generated

    body = payload["payload"]
    assert body["orderId"] == str(event.order_id.value)
    assert body["customerId"] == str(event.customer_id.value)
    assert body["totalAmount"] == {"amount": "200.00", "currency": "RUB"}
    assert body["deliveryAddress"] == _address().to_dict()
    assert body["recipient"] == _recipient().to_dict()
    assert body["comment"] == "Позвонить за час"
    assert len(body["items"]) == 1
    item = body["items"][0]
    assert item["name"] == "Widget"
    assert item["quantity"] == 2
    assert item["unitPrice"] == {"amount": "100.00", "currency": "RUB"}
    assert "productId" in item
    assert "sellerId" in item


def test_order_placed_payload_matches_contract() -> None:
    event = _order_placed_event()
    msg = to_outbox(
        event,
        aggregate_id=str(event.order_id.value),
        correlation_id=uuid4(),
        causation_id=uuid4(),
        tenant_id=None,
    )

    schema: dict[str, Any] = json.loads(
        (EVENTS_DIR / "orders.events.order-placed.v1.schema.json").read_text(
            encoding="utf-8"
        )
    )
    common: dict[str, Any] = json.loads(
        (EVENTS_DIR / "common.schema.json").read_text(encoding="utf-8")
    )

    from referencing import Registry, Resource

    registry = Registry().with_resource(
        "https://python-ee.local/contracts/events/common.schema.json",
        Resource.from_contents(common),
    )
    validator = jsonschema.Draft202012Validator(schema, registry=registry)
    validator.validate(msg.payload["payload"])


def test_optional_comment_is_omitted_when_absent() -> None:
    event = _order_placed_event()
    event = OrderPlaced(
        event_type=event.event_type,
        occurred_at=event.occurred_at,
        order_id=event.order_id,
        customer_id=event.customer_id,
        items=event.items,
        total_amount=event.total_amount,
        placed_at=event.placed_at,
        delivery_address=event.delivery_address,
        recipient=event.recipient,
        comment=None,
    )

    msg = to_outbox(
        event,
        aggregate_id=str(event.order_id.value),
        correlation_id=uuid4(),
        causation_id=uuid4(),
        tenant_id=None,
    )

    assert "comment" not in msg.payload["payload"]


def test_to_outbox_order_shipped() -> None:
    event = _order_shipped_event()

    msg = to_outbox(
        event,
        aggregate_id=str(event.order_id.value),
        correlation_id=uuid4(),
        causation_id=uuid4(),
        tenant_id=None,
    )

    assert msg.event_type == "orders.events.order-shipped"
    assert msg.topic == ORDER_SHIPPED_TOPIC
    body = msg.payload["payload"]
    assert body["orderId"] == str(event.order_id.value)
    assert body["sellerId"] == str(event.seller_id.value)
    assert body["shippedItemIds"] == [str(p.value) for p in event.shipped_item_ids]
    assert body["orderStatus"] == "shipped"
    assert "shippedAt" in body


def test_to_outbox_order_status_changed() -> None:
    event = _order_status_changed_event()

    msg = to_outbox(
        event,
        aggregate_id=str(event.order_id.value),
        correlation_id=uuid4(),
        causation_id=uuid4(),
        tenant_id=None,
    )

    assert msg.event_type == "orders.events.order-status-changed"
    assert msg.topic == ORDER_STATUS_CHANGED_TOPIC
    body = msg.payload["payload"]
    assert body["orderId"] == str(event.order_id.value)
    assert body["fromStatus"] == "new"
    assert body["toStatus"] == "shipped"
    assert body["changedBy"] == {
        "role": "seller",
        "id": str(event.changed_by_id),
    }
    assert body["reason"] == "seller_shipped"
    assert body["version"] == 2

    schema: dict[str, Any] = json.loads(
        (
            EVENTS_DIR / "orders.events.order-status-changed.v1.schema.json"
        ).read_text(encoding="utf-8")
    )
    common: dict[str, Any] = json.loads(
        (EVENTS_DIR / "common.schema.json").read_text(encoding="utf-8")
    )
    from referencing import Registry, Resource

    registry = Registry().with_resource(
        "https://python-ee.local/contracts/events/common.schema.json",
        Resource.from_contents(common),
    )
    jsonschema.Draft202012Validator(schema, registry=registry).validate(body)


def test_to_outbox_unknown_event_raises() -> None:
    from shared.domain.event import DomainEvent

    unknown = DomainEvent(
        event_type="orders.events.unknown",
        occurred_at=datetime.now(UTC),
    )
    with pytest.raises(ValueError, match="unsupported event type"):
        to_outbox(
            unknown,
            aggregate_id="x",
            correlation_id=uuid4(),
            causation_id=uuid4(),
            tenant_id=None,
        )
