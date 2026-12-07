from __future__ import annotations

from abc import ABC, abstractmethod
from uuid import UUID

from modules.delivery.domain.entities import Delivery, OrderDeliverySnapshot
from modules.delivery.domain.value_objects import (
    CourierId,
    DeliveryId,
    DeliveryStatus,
    OrderId,
)
from shared.domain.repository import Repository


class DeliveryRepository(Repository[Delivery, DeliveryId]):
    """Port for Delivery persistence.

    Domain objects are plain Python (not SQLAlchemy-tracked), so handlers
    must call ``update`` explicitly; the infrastructure implementation
    performs the merge.
    """

    @abstractmethod
    async def update(self, delivery: Delivery) -> None: ...

    @abstractmethod
    async def get_for_update(self, id: DeliveryId) -> Delivery | None:
        """Load and lock the row until the transaction ends."""
        ...

    @abstractmethod
    async def get_by_order_id(self, order_id: OrderId) -> Delivery | None: ...

    @abstractmethod
    async def list_page(
        self,
        *,
        page: int,
        page_size: int,
        courier_id: CourierId | None = None,
        status: DeliveryStatus | None = None,
        tenant_id: str | None = None,
    ) -> tuple[list[Delivery], int]:
        """Return ``(items, total)`` ordered by ``created_at DESC, id``.

        ``tenant_id`` matches that tenant plus tenant-less (global) rows.
        """
        ...

    @abstractmethod
    async def count_active_by_courier(
        self, tenant_id: str | None = None
    ) -> dict[UUID, int]:
        """Active (``assigned`` + ``picked_up``) deliveries grouped by courier."""
        ...

    @abstractmethod
    async def list_pending_assignment(self, limit: int) -> list[Delivery]:
        """Oldest deliveries still waiting for a courier."""
        ...


class DeliveryProjectionRepository(ABC):
    """Port for the ``order_delivery_snapshots`` read model."""

    @abstractmethod
    async def get_for_update(self, order_id: OrderId) -> OrderDeliverySnapshot | None:
        """Load and lock the snapshot row (the order may not be projected yet)."""
        ...

    @abstractmethod
    async def upsert(self, projection: OrderDeliverySnapshot) -> None:
        """Insert the snapshot or merge it with the stored one.

        Fields already present in the database must never be overwritten
        with ``NULL`` (events may arrive out of order).
        """
        ...
