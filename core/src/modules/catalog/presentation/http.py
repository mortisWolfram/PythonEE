from __future__ import annotations

from typing import Annotated, Protocol, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query, Request

from modules.catalog.application.queries import GetProduct, ListProducts
from modules.catalog.application.query_handlers import (
    GetProductHandler,
    ListProductsHandler,
)
from modules.catalog.domain.exceptions import ProductNotFoundError
from modules.catalog.presentation.dto import CatalogItemDTO, CatalogPageDTO
from shared.http.errors import ProblemError
from shared.http.identity import Identity, get_identity

router = APIRouter(prefix="/api/v1/catalog", tags=["catalog"])

_CATALOG_ROLES = frozenset({"customer", "seller"})


class CatalogReadHandlers(Protocol):
    """Subset of the composition root needed by the read endpoints."""

    @property
    def list_products(self) -> ListProductsHandler: ...

    @property
    def get_product(self) -> GetProductHandler: ...


def _handlers(request: Request) -> CatalogReadHandlers:
    container = getattr(request.app.state, "container", None)
    if container is None:
        raise ProblemError(
            503,
            "Service Unavailable",
            detail="core is not ready",
        )
    return cast(CatalogReadHandlers, container)


def _ensure_catalog_role(identity: Identity) -> None:
    if identity.role not in _CATALOG_ROLES:
        raise ProblemError(
            403,
            "Forbidden",
            detail="catalog is not available for this role",
        )


@router.get("/products", response_model=CatalogPageDTO)
async def list_products(
    request: Request,
    identity: Annotated[Identity, Depends(get_identity)],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
    seller_id: Annotated[UUID | None, Query(alias="sellerId")] = None,
    q: Annotated[str | None, Query(min_length=1, max_length=128)] = None,
) -> CatalogPageDTO:
    """Paginated product list, newest first."""
    _ensure_catalog_role(identity)
    product_page = await _handlers(request).list_products.handle(
        ListProducts(
            page=page,
            page_size=page_size,
            seller_id=seller_id,
            tenant_id=identity.tenant_id,
            search=q,
        )
    )
    return CatalogPageDTO.from_page(product_page)


@router.get("/products/{productId}", response_model=CatalogItemDTO)
async def get_product(
    request: Request,
    product_id: Annotated[UUID, Path(alias="productId")],
    identity: Annotated[Identity, Depends(get_identity)],
) -> CatalogItemDTO:
    """One product; 404 when missing or outside the caller's tenant."""
    _ensure_catalog_role(identity)
    try:
        product = await _handlers(request).get_product.handle(
            GetProduct(product_id=product_id, tenant_id=identity.tenant_id)
        )
    except ProductNotFoundError as exc:
        raise ProblemError(404, "Not Found", detail="product not found") from exc
    return CatalogItemDTO.from_product(product)
