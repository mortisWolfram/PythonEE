from __future__ import annotations

from uuid import uuid4

import pytest
from pydantic import ValidationError

from modules.orders.application.commands import CreateOrder, ShipOrder
from modules.orders.domain.value_objects import DeliveryAddress, Recipient
from modules.orders.presentation.dto import CreateOrderPayloadDTO
from modules.orders.presentation.kafka_consumer import (
    OrdersCreateEnvelopeHandler,
    OrdersShipEnvelopeHandler,
)
from shared.kafka.envelope import EventEnvelope


class _CapturingCreateHandler:
    def __init__(self) -> None:
        self.commands: list[CreateOrder] = []

    async def handle(self, command: CreateOrder) -> None:
        self.commands.append(command)


class _CapturingShipHandler:
    def __init__(self) -> None:
        self.commands: list[ShipOrder] = []

    async def handle(self, command: ShipOrder) -> None:
        self.commands.append(command)


def _create_payload(*, product: str, order: str) -> dict[str, object]:
    return {
        "orderId": order,
        "customerId": str(uuid4()),
        "items": [{"productId": product, "quantity": 2}],
        "deliveryAddress": {
            "country": "RU",
            "city": "Москва",
            "street": "Тверская",
            "building": "1",
            "apartment": "10",
            "postalCode": "101000",
        },
        "recipient": {"name": "Иван Иванов", "phone": "+79990000000"},
    }


async def test_create_envelope_maps_to_command() -> None:
    customer = uuid4()
    order = str(uuid4())
    product = uuid4()
    payload = _create_payload(product=str(product), order=order)
    payload["customerId"] = str(customer)
    envelope = EventEnvelope.new(
        type="orders.commands.create",
        version=1,
        producer="test",
        payload=payload,
        tenant_id="tenant-42",
        capabilities=["orders.order.create"],
    )

    handler = _CapturingCreateHandler()
    await OrdersCreateEnvelopeHandler(handler)(envelope)  # type: ignore[arg-type]

    assert len(handler.commands) == 1
    cmd = handler.commands[0]
    assert cmd.message_id == envelope.message_id
    assert cmd.correlation_id == envelope.correlation_id
    assert cmd.tenant_id == "tenant-42"
    assert str(cmd.order_id) == order
    assert cmd.customer_id == customer
    assert len(cmd.items) == 1
    assert cmd.items[0].product_id == product
    assert cmd.items[0].quantity == 2
    assert cmd.delivery_address == DeliveryAddress(
        country="RU",
        city="Москва",
        street="Тверская",
        building="1",
        apartment="10",
        postal_code="101000",
    )
    assert cmd.recipient == Recipient(name="Иван Иванов", phone="+79990000000")
    assert cmd.comment is None


async def test_create_envelope_rejects_client_price_and_seller() -> None:
    payload = _create_payload(product=str(uuid4()), order=str(uuid4()))
    items = payload["items"]
    assert isinstance(items, list)
    items[0]["unitPrice"] = "1.00"  # type: ignore[index]
    items[0]["sellerId"] = str(uuid4())  # type: ignore[index]
    envelope = EventEnvelope.new(
        type="orders.commands.create",
        version=1,
        producer="test",
        payload=payload,
    )

    handler = _CapturingCreateHandler()
    with pytest.raises(ValidationError):
        await OrdersCreateEnvelopeHandler(handler)(envelope)  # type: ignore[arg-type]

    assert handler.commands == []


def test_payload_dto_rejects_more_than_100_items() -> None:
    payload = _create_payload(product=str(uuid4()), order=str(uuid4()))
    payload["items"] = [
        {"productId": str(uuid4()), "quantity": 1} for _ in range(101)
    ]

    with pytest.raises(ValidationError):
        CreateOrderPayloadDTO.model_validate(payload)


async def test_ship_envelope_maps_to_command() -> None:
    order = uuid4()
    seller = uuid4()
    envelope = EventEnvelope.new(
        type="orders.commands.ship",
        version=1,
        producer="test",
        payload={
            "orderId": str(order),
            "sellerId": str(seller),
        },
    )

    handler = _CapturingShipHandler()
    await OrdersShipEnvelopeHandler(handler)(envelope)  # type: ignore[arg-type]

    assert len(handler.commands) == 1
    cmd = handler.commands[0]
    assert cmd.order_id == order
    assert cmd.seller_id == seller
    assert cmd.message_id == envelope.message_id
    assert cmd.tenant_id is None
