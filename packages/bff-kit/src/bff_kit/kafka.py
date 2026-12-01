from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any, Protocol
from uuid import UUID, uuid4

import structlog
from pydantic import BaseModel, ConfigDict, Field, field_validator

from bff_kit.settings import BffSettings

log = structlog.get_logger(__name__)

MessageHandler = Callable[["EventEnvelope"], Awaitable[None]]


class EventEnvelope(BaseModel):
    """Kafka message envelope (wire format: camelCase)."""

    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    message_id: UUID = Field(alias="messageId")
    correlation_id: UUID = Field(alias="correlationId")
    causation_id: UUID | None = Field(default=None, alias="causationId")
    type: str
    version: int = Field(ge=1)
    timestamp: datetime
    producer: str
    tenant_id: str | None = Field(default=None, alias="tenantId")
    capabilities: list[str] = Field(default_factory=list)
    payload: dict[str, Any]

    @field_validator("timestamp")
    @classmethod
    def _timestamp_must_be_aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("timestamp must be timezone-aware")
        return value

    @classmethod
    def new(
        cls,
        *,
        type: str,
        producer: str,
        payload: dict[str, Any],
        message_id: UUID | None = None,
        correlation_id: UUID | None = None,
        causation_id: UUID | None = None,
        tenant_id: str | None = None,
        capabilities: list[str] | None = None,
        version: int = 1,
    ) -> EventEnvelope:
        """Build an envelope; pass ``message_id`` from ``Idempotency-Key``."""
        return cls(
            message_id=message_id or uuid4(),
            correlation_id=correlation_id or uuid4(),
            causation_id=causation_id,
            type=type,
            version=version,
            timestamp=datetime.now(UTC),
            producer=producer,
            tenant_id=tenant_id,
            capabilities=capabilities or [],
            payload=payload,
        )

    def to_bytes(self) -> bytes:
        return self.model_dump_json(by_alias=True, exclude_none=True).encode("utf-8")

    @classmethod
    def from_bytes(cls, data: bytes) -> EventEnvelope:
        return cls.model_validate_json(data)


class _AsyncProducer(Protocol):
    async def start(self) -> None: ...
    async def stop(self) -> None: ...
    async def send_and_wait(self, topic: str, **kwargs: Any) -> Any: ...


class _AsyncConsumer(Protocol):
    async def start(self) -> None: ...
    async def stop(self) -> None: ...
    async def getone(self) -> Any: ...
    async def commit(self) -> None: ...


class CommandProducer:
    """Async Kafka producer for BFF commands."""

    def __init__(self, producer: _AsyncProducer) -> None:
        self._producer = producer

    @classmethod
    def from_settings(cls, settings: BffSettings) -> CommandProducer:
        from aiokafka import AIOKafkaProducer

        producer = AIOKafkaProducer(
            bootstrap_servers=settings.kafka_bootstrap_servers,
            client_id=settings.kafka_client_id or settings.service_name,
        )
        return cls(producer)

    async def start(self) -> None:
        await self._producer.start()
        log.info("bff_kafka_producer_started")

    async def stop(self) -> None:
        await self._producer.stop()
        log.info("bff_kafka_producer_stopped")

    async def send(self, topic: str, key: str, envelope: EventEnvelope) -> None:
        await self._producer.send_and_wait(
            topic,
            value=envelope.to_bytes(),
            key=key.encode("utf-8"),
        )
        log.info(
            "bff_command_sent",
            topic=topic,
            key=key,
            message_id=str(envelope.message_id),
            type=envelope.type,
        )


class KafkaEventConsumer:
    """Minimal Kafka consumer for BFF realtime subscriptions."""

    def __init__(
        self,
        consumer: _AsyncConsumer,
        handler: MessageHandler,
        *,
        getone_timeout_s: float = 1.0,
    ) -> None:
        self._consumer = consumer
        self._handler = handler
        self._getone_timeout_s = getone_timeout_s
        self._stopped = False

    @classmethod
    def from_settings(
        cls,
        settings: BffSettings,
        *,
        topic: str,
        group_id: str,
        handler: MessageHandler,
    ) -> KafkaEventConsumer:
        from aiokafka import AIOKafkaConsumer

        consumer = AIOKafkaConsumer(
            topic,
            bootstrap_servers=settings.kafka_bootstrap_servers,
            group_id=group_id,
            client_id=settings.kafka_client_id or settings.service_name,
            enable_auto_commit=False,
            auto_offset_reset="latest",
        )
        return cls(consumer, handler)

    async def stop(self) -> None:
        self._stopped = True

    async def run(self) -> None:
        await self._consumer.start()
        try:
            while not self._stopped:
                try:
                    message = await asyncio.wait_for(
                        self._consumer.getone(),
                        timeout=self._getone_timeout_s,
                    )
                except TimeoutError:
                    continue
                except asyncio.CancelledError:
                    return
                try:
                    envelope = EventEnvelope.from_bytes(message.value)
                    await self._handler(envelope)
                except Exception:
                    log.exception("bff_event_handler_failed", topic=message.topic)
                await self._consumer.commit()
        finally:
            await self._consumer.stop()
            log.info("bff_kafka_consumer_stopped")
