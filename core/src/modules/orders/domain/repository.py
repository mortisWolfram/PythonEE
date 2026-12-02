from __future__ import annotations

from abc import abstractmethod

from modules.orders.domain.entities import Order
from modules.orders.domain.value_objects import (
    CustomerId,
    OrderId,
    OrderStatus,
    SellerId,
)
from shared.domain.repository import Repository


class OrderRepository(Repository[Order, OrderId]):
    """Port for Order persistence.

    ``add`` — persist a new aggregate.
    ``update`` — persist changes to an existing aggregate. Domain objects are
    plain Python (not SQLAlchemy-tracked), so handlers must call ``update``
    explicitly; the infrastructure implementation performs the merge.
    """

    @abstractmethod
    async def update(self, order: Order) -> None: ...

    @abstractmethod
    async def get_or_raise(self, id: OrderId) -> Order:
        """Convenience: ``get`` or raise ``OrderNotFoundError``."""
        ...

    @abstractmethod
    async def get_for_update(self, id: OrderId) -> Order | None:
        """Load an aggregate and lock its row until the transaction ends.

        Used by command handlers that mutate the aggregate so two concurrent
        transitions cannot overwrite each other's status/version.
        """
        ...

    @abstractmethod
    async def list_page(
        self,
        *,
        page: int,
        page_size: int,
        customer_id: CustomerId | None = None,
        seller_id: SellerId | None = None,
        status: OrderStatus | None = None,
        tenant_id: str | None = None,
    ) -> tuple[list[Order], int]:
        """Return ``(items, total)`` ordered by ``created_at DESC, id``.

        ``seller_id`` matches orders that contain at least one item belonging
        to that seller (an order appears once, never per item). ``tenant_id``
        matches that tenant plus tenant-less (global) orders.
        """
        ...
