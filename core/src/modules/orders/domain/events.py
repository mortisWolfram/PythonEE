from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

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
from shared.domain.event import DomainEvent


@dataclass(frozen=True)
class OrderPlacedItem:
    """Flattened snapshot of an order line as it went into the aggregate.

    Kept separate from ``OrderItem`` so that the domain event is an immutable
    fact not coupled to the aggregate's current state.
    """

    product_id: ProductId
    seller_id: SellerId
    name: ProductName
    quantity: int
    unit_price: Money


@dataclass(frozen=True)
class OrderPlaced(DomainEvent):
    order_id: OrderId
    customer_id: CustomerId
    items: tuple[OrderPlacedItem, ...]
    total_amount: Money
    placed_at: datetime
    delivery_address: DeliveryAddress
    recipient: Recipient
    comment: str | None = None


@dataclass(frozen=True)
class OrderShipped(DomainEvent):
    order_id: OrderId
    seller_id: SellerId
    shipped_item_ids: tuple[ProductId, ...]
    shipped_at: datetime
    order_status: OrderStatus


@dataclass(frozen=True)
class OrderStatusChanged(DomainEvent):
    """A single order-status transition after the order was placed.

    ``changed_by_id`` is the actor that triggered the transition (a seller
    here); ``reason`` is a short machine-readable code.
    """

    order_id: OrderId
    from_status: OrderStatus
    to_status: OrderStatus
    changed_at: datetime
    changed_by_role: str
    changed_by_id: UUID
    reason: str
    version: int
