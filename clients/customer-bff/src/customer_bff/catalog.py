from __future__ import annotations

from typing import Annotated, Any, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query, Request

from bff_kit import CoreClient, Identity, ProblemError, require_capability  # type: ignore[import-untyped]
from customer_bff.schemas import CatalogItem, CatalogPage

router = APIRouter(prefix="/customer", tags=["Customer"])

_CATALOG_READ = "catalog.product.read"


def _core(request: Request) -> CoreClient:
    core = getattr(request.app.state, "core", None)
    if core is None:
        raise ProblemError(
            503,
            "Service Unavailable",
            detail="core read API is not configured",
        )
    return cast(CoreClient, core)


def _request_id(request: Request) -> str | None:
    request_id = getattr(request.state, "request_id", None)
    return request_id if isinstance(request_id, str) else None


@router.get("/catalog", response_model=CatalogPage)
async def list_catalog(
    request: Request,
    identity: Annotated[Identity, Depends(require_capability(_CATALOG_READ))],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
    seller_id: Annotated[UUID | None, Query(alias="sellerId")] = None,
    q: Annotated[str | None, Query(min_length=1, max_length=128)] = None,
) -> dict[str, Any]:
    """Proxy ``GET /api/v1/catalog/products`` from the core read API."""
    params: dict[str, Any] = {"page": page, "pageSize": page_size}
    if seller_id is not None:
        params["sellerId"] = str(seller_id)
    if q is not None:
        params["q"] = q

    return cast(
        dict[str, Any],
        await _core(request).get(
            "/api/v1/catalog/products",
            identity=identity,
            params=params,
            request_id=_request_id(request),
        ),
    )


@router.get("/catalog/{productId}", response_model=CatalogItem)
async def get_catalog_product(
    request: Request,
    product_id: Annotated[UUID, Path(alias="productId")],
    identity: Annotated[Identity, Depends(require_capability(_CATALOG_READ))],
) -> dict[str, Any]:
    """Proxy ``GET /api/v1/catalog/products/{productId}``."""
    return cast(
        dict[str, Any],
        await _core(request).get(
            f"/api/v1/catalog/products/{product_id}",
            identity=identity,
            request_id=_request_id(request),
        ),
    )
