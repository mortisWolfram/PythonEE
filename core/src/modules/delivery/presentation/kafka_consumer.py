from __future__ import annotations

from typing import Any

from modules.delivery.application.commands import (
    AssignCourier,
    MarkDelivered,
    ProjectOrderPlaced,
    ProjectOrderShipped,
)
from modules.delivery.application.handlers import (
    AssignCourierHandler,
    MarkDeliveredHandler,
    OrderPlacedProjectionHandler,
    OrderShippedProjectionHandler,
)
from modules.delivery.presentation.dto import (
    MarkDeliveredPayloadDTO,
    OrderPlacedPayloadDTO,
    OrderShippedPayloadDTO,
)
from shared.config.settings import Settings
from shared.idempotency.store import IdempotencyStore
from shared.kafka.consumer import KafkaConsumer
from shared.kafka.envelope import EventEnvelope
from shared.kafka.producer import KafkaProducer
from shared.kafka.serializer import JsonSerializer

ORDER_PLACED_TOPIC = "orders.events.order-placed.v1"
ORDER_SHIPPED_TOPIC = "orders.events.order-shipped.v1"
MARK_DELIVERED_TOPIC = "delivery.commands.mark-delivered.v1"


class DeliveryOrderPlacedEnvelopeHandler:
    """Adapter: ``order-placed`` envelope → projection → optional assignment."""

    def __init__(
        self,
        projection_handler: OrderPlacedProjectionHandler,
        assign_handler: AssignCourierHandler,
    ) -> None:
        self._projection_handler = projection_handler
        self._assign_handler = assign_handler

    async def __call__(self, envelope: EventEnvelope) -> None:
        dto = OrderPlacedPayloadDTO.model_validate(envelope.payload)
        command = ProjectOrderPlaced(
            order_id=dto.order_id,
            tenant_id=envelope.tenant_id,
            address=dto.delivery_address.to_value_object(),
            recipient=dto.recipient.to_value_object(),
            items=tuple(item.to_value_object() for item in dto.items),
        )
        delivery_id = await self._projection_handler.handle(command)
        if delivery_id is not None:
            await self._assign_handler.handle(
                AssignCourier(
                    delivery_id=delivery_id,
                    message_id=envelope.message_id,
                    correlation_id=envelope.correlation_id,
                    tenant_id=envelope.tenant_id,
                )
            )


class DeliveryOrderShippedEnvelopeHandler:
    """Adapter: ``order-shipped`` envelope → projection → optional assignment."""

    def __init__(
        self,
        projection_handler: OrderShippedProjectionHandler,
        assign_handler: AssignCourierHandler,
    ) -> None:
        self._projection_handler = projection_handler
        self._assign_handler = assign_handler

    async def __call__(self, envelope: EventEnvelope) -> None:
        dto = OrderShippedPayloadDTO.model_validate(envelope.payload)
        command = ProjectOrderShipped(
            order_id=dto.order_id,
            tenant_id=envelope.tenant_id,
            order_status=dto.order_status,
            shipped_at=dto.shipped_at,
        )
        delivery_id = await self._projection_handler.handle(command)
        if delivery_id is not None:
            await self._assign_handler.handle(
                AssignCourier(
                    delivery_id=delivery_id,
                    message_id=envelope.message_id,
                    correlation_id=envelope.correlation_id,
                    tenant_id=envelope.tenant_id,
                )
            )


class DeliveryMarkDeliveredEnvelopeHandler:
    """Adapter: ``mark-delivered`` command envelope → ``MarkDeliveredHandler``."""

    def __init__(self, handler: MarkDeliveredHandler) -> None:
        self._handler = handler

    async def __call__(self, envelope: EventEnvelope) -> None:
        dto = MarkDeliveredPayloadDTO.model_validate(envelope.payload)
        await self._handler.handle(
            MarkDelivered(
                delivery_id=dto.delivery_id,
                courier_id=dto.courier_id,
                message_id=envelope.message_id,
                correlation_id=envelope.correlation_id,
                tenant_id=envelope.tenant_id,
            )
        )


def _build_aiokafka_consumer(
    *, topic: str, settings: Settings, group_id_suffix: str
) -> Any:
    from aiokafka import AIOKafkaConsumer

    return AIOKafkaConsumer(
        topic,
        bootstrap_servers=settings.kafka_bootstrap_servers,
        group_id=f"{settings.kafka_group_id}.{group_id_suffix}",
        enable_auto_commit=False,
        auto_offset_reset="earliest",
    )


def build_delivery_order_placed_consumer(
    *,
    settings: Settings,
    idempotency: IdempotencyStore,
    projection_handler: OrderPlacedProjectionHandler,
    assign_handler: AssignCourierHandler,
    dlq_producer: KafkaProducer | None = None,
) -> KafkaConsumer:
    return KafkaConsumer(
        consumer=_build_aiokafka_consumer(
            topic=ORDER_PLACED_TOPIC,
            settings=settings,
            group_id_suffix="delivery.order-placed",
        ),
        serializer=JsonSerializer(),
        idempotency=idempotency,
        handler=DeliveryOrderPlacedEnvelopeHandler(
            projection_handler, assign_handler
        ),
        dlq_producer=dlq_producer,
    )


def build_delivery_order_shipped_consumer(
    *,
    settings: Settings,
    idempotency: IdempotencyStore,
    projection_handler: OrderShippedProjectionHandler,
    assign_handler: AssignCourierHandler,
    dlq_producer: KafkaProducer | None = None,
) -> KafkaConsumer:
    return KafkaConsumer(
        consumer=_build_aiokafka_consumer(
            topic=ORDER_SHIPPED_TOPIC,
            settings=settings,
            group_id_suffix="delivery.order-shipped",
        ),
        serializer=JsonSerializer(),
        idempotency=idempotency,
        handler=DeliveryOrderShippedEnvelopeHandler(
            projection_handler, assign_handler
        ),
        dlq_producer=dlq_producer,
    )


def build_delivery_mark_delivered_consumer(
    *,
    settings: Settings,
    idempotency: IdempotencyStore,
    handler: MarkDeliveredHandler,
    dlq_producer: KafkaProducer | None = None,
) -> KafkaConsumer:
    return KafkaConsumer(
        consumer=_build_aiokafka_consumer(
            topic=MARK_DELIVERED_TOPIC,
            settings=settings,
            group_id_suffix="delivery.mark-delivered",
        ),
        serializer=JsonSerializer(),
        idempotency=idempotency,
        handler=DeliveryMarkDeliveredEnvelopeHandler(handler),
        dlq_producer=dlq_producer,
    )
