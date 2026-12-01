from __future__ import annotations

from abc import abstractmethod
from collections.abc import Sequence

from modules.catalog.domain.entities import Product
from modules.catalog.domain.value_objects import ProductId, SellerId
from shared.domain.repository import Repository


class ProductRepository(Repository[Product, ProductId]):
    """Port for Product persistence."""

    @abstractmethod
    async def get_or_raise(self, id: ProductId) -> Product: ...

    @abstractmethod
    async def get_many(
        self,
        ids: Sequence[ProductId],
        tenant_id: str | None = None,
    ) -> list[Product]:
        """Return products visible to ``tenant_id`` in one query.

        ``tenant_id`` matches that tenant plus tenant-less (global) products.
        Unknown ids are simply absent from the result.
        """
        ...

    @abstractmethod
    async def list_page(
        self,
        *,
        page: int,
        page_size: int,
        seller_id: SellerId | None = None,
        tenant_id: str | None = None,
        search: str | None = None,
    ) -> tuple[list[Product], int]:
        """Return ``(items, total)`` ordered by newest first.

        ``tenant_id`` matches that tenant plus tenant-less (global) products;
        ``search`` is a case-insensitive substring match on the product name.
        """
