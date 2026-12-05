"""In-memory fakes for delivery application unit tests."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from types import TracebackType
from typing import Self
from uuid import UUID

from modules.delivery.application.ports import CourierDirectory, CourierInfo
from modules.delivery.application.unit_of_work import DeliveryUnitOfWork
from modules.delivery.domain.entities import Delivery, OrderDeliverySnapshot
from modules.delivery.domain.repository import (
    DeliveryProjectionRepository,
    DeliveryRepository,
)
from modules.delivery.domain.value_objects import (
    Address,
    CourierId,
    DeliveryId,
    DeliveryItem,
    DeliveryStatus,
    OrderId,
    Recipient,
)
from shared.outbox.model import OutboxMessage
from shared.outbox.repository import OutboxRepository


class Storage:
    def __init__(self) -> None:
        self.deliveries: dict[UUID, Delivery] = {}
        self.projections: dict[UUID, OrderDeliverySnapshot] = {}
        self.messages: list[OutboxMessage] = []
        self.commits = 0
        self.rollbacks = 0


class FakeDeliveryRepository(DeliveryRepository):
    def __init__(self, storage: Storage) -> None:
        self._s = storage

    async def add(self, delivery: Delivery) -> None:
        self._s.deliveries[delivery.id.value] = delivery

    async def update(self, delivery: Delivery) -> None:
        self._s.deliveries[delivery.id.value] = delivery

    async def get(self, id: DeliveryId) -> Delivery | None:
        return self._s.deliveries.get(id.value)

    async def get_for_update(self, id: DeliveryId) -> Delivery | None:
        return self._s.deliveries.get(id.value)

    async def get_by_order_id(self, order_id: OrderId) -> Delivery | None:
        for delivery in self._s.deliveries.values():
            if delivery.order_id == order_id:
                return delivery
        return None

    async def list_page(
        self,
        *,
        page: int,
        page_size: int,
        courier_id: CourierId | None = None,
        status: DeliveryStatus | None = None,
        tenant_id: str | None = None,
    ) -> tuple[list[Delivery], int]:
        items = [
            delivery
            for delivery in self._s.deliveries.values()
            if (courier_id is None or delivery.courier_id == courier_id)
            and (status is None or delivery.status is status)
            and (
                tenant_id is None
                or delivery.tenant_id in (None, tenant_id)
            )
        ]
        # created_at DESC, id ASC (stable sort keeps the id order inside a
        # timestamp).
        items.sort(key=lambda d: str(d.id.value))
        items.sort(key=lambda d: d.created_at, reverse=True)
        start = (page - 1) * page_size
        return items[start : start + page_size], len(items)

    async def count_active_by_courier(
        self, tenant_id: str | None = None
    ) -> dict[UUID, int]:
        counts: dict[UUID, int] = {}
        for delivery in self._s.deliveries.values():
            if delivery.status not in (
                DeliveryStatus.ASSIGNED,
                DeliveryStatus.PICKED_UP,
            ):
                continue
            if delivery.courier_id is None:
                continue
            if tenant_id is not None and delivery.tenant_id not in (None, tenant_id):
                continue
            key = delivery.courier_id.value
            counts[key] = counts.get(key, 0) + 1
        return counts

    async def list_pending_assignment(self, limit: int) -> list[Delivery]:
        pending = [
            delivery
            for delivery in self._s.deliveries.values()
            if delivery.status is DeliveryStatus.PENDING_ASSIGNMENT
        ]
        pending.sort(key=lambda d: d.created_at)
        return pending[:limit]


class FakeProjectionRepository(DeliveryProjectionRepository):
    def __init__(self, storage: Storage) -> None:
        self._s = storage

    async def get_for_update(
        self, order_id: OrderId
    ) -> OrderDeliverySnapshot | None:
        return self._s.projections.get(order_id.value)

    async def upsert(self, projection: OrderDeliverySnapshot) -> None:
        existing = self._s.projections.get(projection.order_id.value)
        if existing is None:
            self._s.projections[projection.order_id.value] = projection
            return
        for attribute in (
            "address",
            "recipient",
            "items",
            "order_status",
            "shipped_at",
            "tenant_id",
        ):
            value = getattr(projection, attribute)
            if value is not None:
                setattr(existing, attribute, value)
        existing.updated_at = projection.updated_at


class FakeOutboxRepository(OutboxRepository):
    def __init__(self, storage: Storage) -> None:
        self._s = storage

    async def add(self, message: OutboxMessage) -> None:
        self._s.messages.append(message)

    async def fetch_unpublished(
        self, *, limit: int, max_attempts: int = 10
    ) -> list[OutboxMessage]:
        return []

    async def mark_published(self, message_id: UUID) -> None:
        return None

    async def record_failure(self, message_id: UUID, error: str) -> None:
        return None


class FakeUnitOfWork(DeliveryUnitOfWork):
    def __init__(self, storage: Storage) -> None:
        self._storage = storage
        self._deliveries = FakeDeliveryRepository(storage)
        self._projections = FakeProjectionRepository(storage)
        self._outbox = FakeOutboxRepository(storage)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if exc_type is not None:
            self._storage.rollbacks += 1

    @property
    def deliveries(self) -> DeliveryRepository:
        return self._deliveries

    @property
    def projections(self) -> DeliveryProjectionRepository:
        return self._projections

    @property
    def outbox(self) -> OutboxRepository:
        return self._outbox

    async def commit(self) -> None:
        self._storage.commits += 1

    async def rollback(self) -> None:
        self._storage.rollbacks += 1


class FakeCourierDirectory(CourierDirectory):
    def __init__(self, couriers: Sequence[CourierInfo] = ()) -> None:
        self.couriers = list(couriers)

    async def list_active(self, tenant_id: str | None) -> list[CourierInfo]:
        return [
            courier
            for courier in self.couriers
            if tenant_id is None or courier.tenant_id in (None, tenant_id)
        ]

    async def get_active(
        self, courier_id: UUID, tenant_id: str | None
    ) -> CourierInfo | None:
        for courier in await self.list_active(tenant_id):
            if courier.id == courier_id:
                return courier
        return None


def make_address() -> Address:
    return Address(
        country="RU",
        city="Москва",
        street="Тверская",
        building="1",
        apartment="10",
        postal_code="101000",
    )


def make_recipient() -> Recipient:
    return Recipient(name="Иван Иванов", phone="+79990000000")


def make_items() -> list[DeliveryItem]:
    return [DeliveryItem(product_id=UUID(int=1), name="Widget", quantity=2)]


def make_delivery(
    *,
    tenant_id: str | None = "tenant-1",
    created_at: datetime | None = None,
    for_order: UUID | None = None,
) -> Delivery:
    return Delivery.create(
        order_id=OrderId(for_order or UUID(int=2)),
        address=make_address(),
        recipient=make_recipient(),
        items=make_items(),
        tenant_id=tenant_id,
        now=created_at or datetime(2026, 1, 1, tzinfo=UTC),
    )
