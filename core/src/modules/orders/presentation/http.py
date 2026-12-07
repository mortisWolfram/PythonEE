from __future__ import annotations

from typing import Annotated, Literal, Protocol, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query, Request

from modules.orders.application.queries import GetOrder, ListOrders, OrderActor
from modules.orders.application.query_handlers import (
    GetOrderHandler,
    ListOrdersHandler,
)
from modules.orders.domain.exceptions import AccessDeniedError, OrderNotFoundError
from modules.orders.domain.value_objects import SellerId
from modules.orders.presentation.read_dto import (
    OrderDTO,
    OrderPageDTO,
    OrderStatusDTO,
    SellerOrderDTO,
    SellerOrderPageDTO,
)
from shared.http.errors import ProblemError
from shared.http.identity import Identity, get_identity

router = APIRouter(prefix="/api/v1", tags=["orders"])

OrderStatusFilter = Literal["new", "partially_shipped", "shipped", "delivered"]


class OrderReadHandlers(Protocol):
    """Subset of the composition root needed by the read endpoints."""

    @property
    def list_orders(self) -> ListOrdersHandler: ...

    @property
    def get_order(self) -> GetOrderHandler: ...


def _handlers(request: Request) -> OrderReadHandlers:
    container = getattr(request.app.state, "container", None)
    if container is None:
        raise ProblemError(
            503,
            "Service Unavailable",
            detail="core is not ready",
        )
    return cast(OrderReadHandlers, container)


def _actor(identity: Identity) -> OrderActor:
    return OrderActor(
        role=identity.role,
        user_id=identity.user_id,
        tenant_id=identity.tenant_id,
    )


def _ensure_order_role(identity: Identity) -> None:
    if identity.role == "courier":
        raise ProblemError(
            403,
            "Forbidden",
            detail="orders are not available to couriers directly",
        )


@router.get("/orders", response_model=OrderPageDTO | SellerOrderPageDTO)
async def list_orders(
    request: Request,
    identity: Annotated[Identity, Depends(get_identity)],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
    customer_id: Annotated[UUID | None, Query(alias="customerId")] = None,
    seller_id: Annotated[UUID | None, Query(alias="sellerId")] = None,
    status: Annotated[OrderStatusFilter | None, Query()] = None,
) -> OrderPageDTO | SellerOrderPageDTO:
    """Paginated order list scoped to the caller's own orders."""
    _ensure_order_role(identity)
    # Contract (core-read-api §2.3): an explicitly passed scope must match the
    # authenticated identity. The actual filter is still forced from identity
    # in the handler; this only rejects contradictory input.
    if customer_id is not None and customer_id != identity.user_id:
        raise ProblemError(
            403,
            "Forbidden",
            detail="customerId does not match the authenticated user",
        )
    if seller_id is not None and seller_id != identity.user_id:
        raise ProblemError(
            403,
            "Forbidden",
            detail="sellerId does not match the authenticated user",
        )
    actor = _actor(identity)
    order_page = await _handlers(request).list_orders.handle(
        ListOrders(
            actor=actor,
            page=page,
            page_size=page_size,
            customer_id=customer_id,
            seller_id=seller_id,
            status=status,
        )
    )
    if identity.role == "seller":
        return SellerOrderPageDTO.from_page(order_page, SellerId(identity.user_id))
    return OrderPageDTO.from_page(order_page)


@router.get("/orders/{orderId}", response_model=OrderDTO | SellerOrderDTO)
async def get_order(
    request: Request,
    order_id: Annotated[UUID, Path(alias="orderId")],
    identity: Annotated[Identity, Depends(get_identity)],
) -> OrderDTO | SellerOrderDTO:
    """One order; sellers see only their own items, couriers get 403."""
    _ensure_order_role(identity)
    try:
        order = await _handlers(request).get_order.handle(
            GetOrder(actor=_actor(identity), order_id=order_id)
        )
    except OrderNotFoundError as exc:
        raise ProblemError(404, "Not Found", detail="order not found") from exc
    except AccessDeniedError as exc:
        raise ProblemError(
            403,
            "Forbidden",
            detail="order is not accessible to the current user",
        ) from exc

    if identity.role == "seller":
        return SellerOrderDTO.from_order(order, SellerId(identity.user_id))
    return OrderDTO.from_order(order)


@router.get("/orders/{orderId}/status", response_model=OrderStatusDTO)
async def get_order_status(
    request: Request,
    order_id: Annotated[UUID, Path(alias="orderId")],
    identity: Annotated[Identity, Depends(get_identity)],
) -> OrderStatusDTO:
    """Lightweight order snapshot for the SSE handshake (§2.5)."""
    _ensure_order_role(identity)
    try:
        order = await _handlers(request).get_order.handle(
            GetOrder(actor=_actor(identity), order_id=order_id)
        )
    except OrderNotFoundError as exc:
        raise ProblemError(404, "Not Found", detail="order not found") from exc
    except AccessDeniedError as exc:
        raise ProblemError(
            403,
            "Forbidden",
            detail="order is not accessible to the current user",
        ) from exc
    return OrderStatusDTO.from_order(order)
