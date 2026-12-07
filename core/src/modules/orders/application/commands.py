from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from modules.orders.domain.value_objects import DeliveryAddress, Recipient
from shared.application.command import Command


@dataclass(frozen=True)
class CreateOrderItemInput:
    """Wire-friendly item from the command payload.

    Only ``product_id`` and ``quantity`` are accepted: price, seller and name
    are resolved from the catalog by the handler, never trusted from a client.
    """

    product_id: UUID
    quantity: int


@dataclass(frozen=True)
class CreateOrder(Command):
    message_id: UUID
    correlation_id: UUID
    tenant_id: str | None
    order_id: UUID
    customer_id: UUID
    items: tuple[CreateOrderItemInput, ...]
    delivery_address: DeliveryAddress
    recipient: Recipient
    comment: str | None = None


@dataclass(frozen=True)
class ShipOrder(Command):
    message_id: UUID
    correlation_id: UUID
    tenant_id: str | None
    order_id: UUID
    seller_id: UUID


@dataclass(frozen=True)
class CompleteOrderDelivery(Command):
    """Inbound ``delivery.events.delivery-completed.v1`` as a command."""

    message_id: UUID
    correlation_id: UUID
    tenant_id: str | None
    order_id: UUID
    courier_id: UUID
    delivered_at: datetime
