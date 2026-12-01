from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from modules.catalog.domain.entities import Product
from shared.application.query import Query


@dataclass(frozen=True)
class ListProducts(Query):
    """Read-side request: paginated catalog list with optional filters."""

    page: int = 1
    page_size: int = 20
    seller_id: UUID | None = None
    tenant_id: str | None = None
    search: str | None = None


@dataclass(frozen=True)
class GetProduct(Query):
    """Read-side request: one product visible to the current tenant."""

    product_id: UUID
    tenant_id: str | None = None


@dataclass(frozen=True)
class GetProductsByIds(Query):
    """Read-side request: bulk lookup used by checkout pre-validation.

    Missing ids are simply absent from the result; the caller decides whether
    that is an error.
    """

    product_ids: tuple[UUID, ...]
    tenant_id: str | None = None


@dataclass(frozen=True)
class ProductPage:
    """Application read model: one page of products plus the total count."""

    items: list[Product]
    page: int
    page_size: int
    total: int
