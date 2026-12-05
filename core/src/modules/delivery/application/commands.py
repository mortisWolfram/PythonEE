from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from modules.delivery.domain.value_objects import Address, DeliveryItem, Recipient
from shared.application.command import Command


@dataclass(frozen=True, kw_only=True)
class AssignCourier(Command):
    """Assign a courier to a delivery.

    ``courier_id`` set means a manual assignment; otherwise the least loaded
    active courier is selected automatically.
    """

    delivery_id: UUID
    message_id: UUID
    correlation_id: UUID
    tenant_id: str | None
    courier_id: UUID | None = None
    actor_id: UUID | None = None


@dataclass(frozen=True, kw_only=True)
class MarkDelivered(Command):
    """A courier marks the delivery as delivered (``mark-delivered.v1``)."""

    delivery_id: UUID
    courier_id: UUID
    message_id: UUID
    correlation_id: UUID
    tenant_id: str | None


@dataclass(frozen=True, kw_only=True)
class ProjectOrderPlaced(Command):
    """Update the delivery snapshot from ``orders.events.order-placed.v1``."""

    order_id: UUID
    tenant_id: str | None
    address: Address
    recipient: Recipient
    items: tuple[DeliveryItem, ...]


@dataclass(frozen=True, kw_only=True)
class ProjectOrderShipped(Command):
    """Update the delivery snapshot from ``orders.events.order-shipped.v1``."""

    order_id: UUID
    tenant_id: str | None
    order_status: str
    shipped_at: datetime
