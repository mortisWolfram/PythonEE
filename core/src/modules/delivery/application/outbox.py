from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field

from modules.delivery.domain.events import DeliveryAssigned, DeliveryCompleted
from shared.domain.event import DomainEvent
from shared.kafka.envelope import EventEnvelope
from shared.outbox.model import OutboxMessage

DELIVERY_ASSIGNED_TOPIC = "delivery.events.delivery-assigned.v1"
DELIVERY_COMPLETED_TOPIC = "delivery.events.delivery-completed.v1"

PRODUCER_NAME = "core.delivery"

_EVENT_TOPIC_BY_TYPE: dict[str, str] = {
    "delivery.events.delivery-assigned": DELIVERY_ASSIGNED_TOPIC,
    "delivery.events.delivery-completed": DELIVERY_COMPLETED_TOPIC,
}


def topic_for_event(event_type: str) -> str:
    try:
        return _EVENT_TOPIC_BY_TYPE[event_type]
    except KeyError as exc:
        raise ValueError(f"no topic mapping for event type {event_type!r}") from exc


# payload DTOs (wire format: camelCase)


class _DeliveryAssignedPayloadDTO(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True)

    delivery_id: str = Field(alias="deliveryId")
    order_id: str = Field(alias="orderId")
    courier_id: str = Field(alias="courierId")
    assigned_at: str = Field(alias="assignedAt")


class _DeliveryCompletedPayloadDTO(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True)

    delivery_id: str = Field(alias="deliveryId")
    order_id: str = Field(alias="orderId")
    courier_id: str = Field(alias="courierId")
    delivered_at: str = Field(alias="deliveredAt")


def _payload_for(event: DomainEvent) -> dict[str, Any]:
    if isinstance(event, DeliveryAssigned):
        dto = _DeliveryAssignedPayloadDTO(
            delivery_id=str(event.delivery_id.value),
            order_id=str(event.order_id.value),
            courier_id=str(event.courier_id.value),
            assigned_at=event.assigned_at.isoformat(),
        )
        return dto.model_dump(by_alias=True, mode="json")

    if isinstance(event, DeliveryCompleted):
        completed = _DeliveryCompletedPayloadDTO(
            delivery_id=str(event.delivery_id.value),
            order_id=str(event.order_id.value),
            courier_id=str(event.courier_id.value),
            delivered_at=event.delivered_at.isoformat(),
        )
        return completed.model_dump(by_alias=True, mode="json")

    raise ValueError(f"unsupported event type: {type(event).__name__}")


def to_outbox(
    event: DomainEvent,
    *,
    aggregate_id: str,
    correlation_id: UUID,
    causation_id: UUID,
    tenant_id: str | None,
) -> OutboxMessage:
    """Wrap a delivery domain event into an ``OutboxMessage``."""
    envelope = EventEnvelope(
        message_id=uuid4(),
        correlation_id=correlation_id,
        causation_id=causation_id,
        type=event.event_type,
        version=1,
        timestamp=event.occurred_at,
        producer=PRODUCER_NAME,
        tenant_id=tenant_id,
        capabilities=[],
        payload=_payload_for(event),
    )
    return OutboxMessage(
        id=uuid4(),
        aggregate_id=aggregate_id,
        event_type=event.event_type,
        topic=topic_for_event(event.event_type),
        payload=envelope.model_dump(mode="json"),
        attempts=0,
    )
