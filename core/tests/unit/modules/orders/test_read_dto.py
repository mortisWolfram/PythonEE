"""Unit tests for the lightweight order status snapshot (core-read-api §2.5)."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from modules.orders.domain.entities import Order, OrderItem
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
from modules.orders.presentation.read_dto import OrderStatusDTO

CUSTOMER_ID = UUID("22222222-2222-4222-8222-222222222222")
SELLER_ID = UUID("5f5f5f5f-5f5f-4f5f-8f5f-5f5f5f5f5f5f")

CREATED_AT = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
SHIPPED_AT = datetime(2026, 1, 2, 11, 0, tzinfo=UTC)
DELIVERED_AT = datetime(2026, 1, 3, 12, 0, tzinfo=UTC)


def _order(
    *,
    status: OrderStatus = OrderStatus.CREATED,
    shipped_at: datetime | None = None,
    delivered_at: datetime | None = None,
    version: int = 1,
) -> Order:
    order = Order.create(
        order_id=OrderId.generate(),
        customer_id=CustomerId(CUSTOMER_ID),
        items=[
            OrderItem(
                product_id=ProductId(uuid4()),
                seller_id=SellerId(SELLER_ID),
                name=ProductName("Widget"),
                quantity=1,
                unit_price=Money.of("100.00"),
            )
        ],
        delivery_address=DeliveryAddress(
            country="RU",
            city="Москва",
            street="Тверская",
            building="1",
            postal_code="101000",
        ),
        recipient=Recipient(name="Иван Иванов", phone="+79990000000"),
    )
    order.pull_events()
    order.created_at = CREATED_AT
    order.status = status
    order.shipped_at = shipped_at
    order.delivered_at = delivered_at
    order.version = version
    return order


@pytest.mark.parametrize(
    ("status", "wire_status", "shipped_at", "delivered_at", "expected_changed_at"),
    [
        (OrderStatus.CREATED, "new", None, None, CREATED_AT),
        (OrderStatus.PARTIALLY_SHIPPED, "partially_shipped", None, None, CREATED_AT),
        (OrderStatus.PARTIALLY_SHIPPED, "partially_shipped", SHIPPED_AT, None, SHIPPED_AT),
        (OrderStatus.SHIPPED, "shipped", SHIPPED_AT, None, SHIPPED_AT),
        (OrderStatus.DELIVERED, "delivered", SHIPPED_AT, DELIVERED_AT, DELIVERED_AT),
    ],
)
def test_status_dto_changed_at_per_status(
    status: OrderStatus,
    wire_status: str,
    shipped_at: datetime | None,
    delivered_at: datetime | None,
    expected_changed_at: datetime,
) -> None:
    order = _order(
        status=status,
        shipped_at=shipped_at,
        delivered_at=delivered_at,
        version=4,
    )

    dto = OrderStatusDTO.from_order(order)

    assert dto.order_id == order.id.value
    assert dto.status == wire_status
    assert dto.version == 4
    assert dto.changed_at == expected_changed_at


@pytest.mark.parametrize(
    ("status", "shipped_at", "delivered_at"),
    [
        (OrderStatus.SHIPPED, None, None),
        (OrderStatus.DELIVERED, SHIPPED_AT, None),
    ],
)
def test_status_dto_falls_back_to_created_at_when_timestamp_missing(
    status: OrderStatus,
    shipped_at: datetime | None,
    delivered_at: datetime | None,
) -> None:
    order = _order(status=status, shipped_at=shipped_at, delivered_at=delivered_at)

    dto = OrderStatusDTO.from_order(order)

    assert dto.changed_at == order.created_at


def test_status_dto_maps_created_to_wire_status_new() -> None:
    order = _order(status=OrderStatus.CREATED)

    dto = OrderStatusDTO.from_order(order)

    assert dto.status == "new"


def test_status_dto_serializes_camel_case_aliases() -> None:
    order = _order(status=OrderStatus.SHIPPED, shipped_at=SHIPPED_AT, version=2)

    payload = OrderStatusDTO.from_order(order).model_dump(by_alias=True, mode="json")

    assert set(payload) == {"orderId", "status", "version", "changedAt"}
    assert payload["orderId"] == str(order.id.value)
    assert payload["status"] == "shipped"
    assert payload["version"] == 2
    assert payload["changedAt"] == SHIPPED_AT.isoformat().replace("+00:00", "Z")
