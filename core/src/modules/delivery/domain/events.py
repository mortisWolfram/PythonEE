from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from modules.delivery.domain.value_objects import (
    CourierId,
    DeliveryId,
    OrderId,
)
from shared.domain.event import DomainEvent

DELIVERY_ASSIGNED_EVENT_TYPE = "delivery.events.delivery-assigned"
DELIVERY_COMPLETED_EVENT_TYPE = "delivery.events.delivery-completed"


@dataclass(frozen=True)
class DeliveryAssigned(DomainEvent):
    """A courier was assigned to a delivery.

    Wire payload: ``delivery.events.delivery-assigned.v1``.
    """

    delivery_id: DeliveryId
    order_id: OrderId
    courier_id: CourierId
    assigned_at: datetime


@dataclass(frozen=True)
class DeliveryCompleted(DomainEvent):
    """The courier marked the delivery as delivered.

    Wire payload: ``delivery.events.delivery-completed.v1``.
    """

    delivery_id: DeliveryId
    order_id: OrderId
    courier_id: CourierId
    delivered_at: datetime
