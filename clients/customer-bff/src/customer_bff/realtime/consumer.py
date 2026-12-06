"""Kafka consumer handler translating status events into hub frames."""

from __future__ import annotations

import structlog
from pydantic import ValidationError

from bff_kit import EventEnvelope  # type: ignore[import-untyped]
from customer_bff.realtime.hub import OrderStatusHub
from customer_bff.schemas import OrderStatusChangedPayload, OrderStatusEvent

log = structlog.get_logger(__name__)

EVENT_TYPE = "orders.events.order-status-changed"


class OrderStatusEventHandler:
    """``MessageHandler`` for ``orders.events.order-status-changed.v1``."""

    def __init__(self, hub: OrderStatusHub) -> None:
        self._hub = hub

    async def __call__(self, envelope: EventEnvelope) -> None:
        if envelope.type != EVENT_TYPE:
            log.warning(
                "order_status_event_unexpected_type",
                message_id=str(envelope.message_id),
                type=envelope.type,
            )
            return

        try:
            payload = OrderStatusChangedPayload.model_validate(envelope.payload)
        except ValidationError:
            log.warning(
                "order_status_event_malformed",
                message_id=str(envelope.message_id),
            )
            return

        frame = OrderStatusEvent(
            order_id=payload.order_id,
            status=payload.to_status,
            from_status=payload.from_status,
            changed_at=payload.changed_at,
            version=payload.version,
        )
        self._hub.publish((envelope.tenant_id or "", str(payload.order_id)), frame)

        log.info(
            "order_status_event_published",
            order_id=str(payload.order_id),
            status=payload.to_status,
            version=payload.version,
        )
