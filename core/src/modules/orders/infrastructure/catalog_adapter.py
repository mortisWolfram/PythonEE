from __future__ import annotations

from collections.abc import Mapping, Sequence
from uuid import UUID

from modules.catalog.application.queries import GetProductsByIds
from modules.catalog.application.query_handlers import GetProductsByIdsHandler
from modules.orders.application.ports import CatalogProductSnapshot


class CatalogProductAdapter:
    """``ProductCatalogPort`` backed by the catalog module's read handler.

    A single ``get_many`` call performs exactly one SQL ``IN`` query, even
    when the order contains many items.
    """

    def __init__(self, handler: GetProductsByIdsHandler) -> None:
        self._handler = handler

    async def get_many(
        self,
        product_ids: Sequence[UUID],
        tenant_id: str | None,
    ) -> Mapping[UUID, CatalogProductSnapshot]:
        products = await self._handler.handle(
            GetProductsByIds(
                product_ids=tuple(product_ids),
                tenant_id=tenant_id,
            )
        )
        return {
            product.id.value: CatalogProductSnapshot(
                product_id=product.id.value,
                seller_id=product.seller_id.value,
                name=product.name.value,
                unit_price=product.price.amount,
                currency=product.price.currency,
                available_quantity=product.quantity,
            )
            for product in products
        }
