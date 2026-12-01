from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol
from uuid import UUID


@dataclass(frozen=True)
class CatalogProductSnapshot:
    """Trusted catalog data required to build an order line.

    Prices never come from the client: the checkout handler reads them from
    the catalog through ``ProductCatalogPort``.
    """

    product_id: UUID
    seller_id: UUID
    name: str
    unit_price: Decimal
    currency: str
    available_quantity: int


class ProductCatalogPort(Protocol):
    """Port: bulk read of products visible to the order's tenant."""

    async def get_many(
        self,
        product_ids: Sequence[UUID],
        tenant_id: str | None,
    ) -> Mapping[UUID, CatalogProductSnapshot]: ...
