from __future__ import annotations

from typing import Annotated, Literal, Protocol, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query, Request

from modules.delivery.application.queries import (
    DeliveryActor,
    GetDelivery,
    ListDeliveries,
)
from modules.delivery.application.query_handlers import (
    GetDeliveryHandler,
    ListDeliveriesHandler,
)
from modules.delivery.domain.exceptions import AccessDeniedError, DeliveryNotFoundError
from modules.delivery.presentation.read_dto import DeliveryDTO, DeliveryPageDTO
from shared.http.errors import ProblemError
from shared.http.identity import Identity, get_identity

router = APIRouter(prefix="/api/v1", tags=["deliveries"])

DeliveryStatusFilter = Literal[
    "pending_assignment",
    "assigned",
    "picked_up",
    "delivered",
    "failed",
]


class DeliveryReadHandlers(Protocol):
    """Subset of the composition root needed by the delivery read endpoints."""

    @property
    def list_deliveries(self) -> ListDeliveriesHandler: ...

    @property
    def get_delivery(self) -> GetDeliveryHandler: ...


def _handlers(request: Request) -> DeliveryReadHandlers:
    container = getattr(request.app.state, "container", None)
    if container is None:
        raise ProblemError(
            503,
            "Service Unavailable",
            detail="core is not ready",
        )
    return cast(DeliveryReadHandlers, container)


def _actor(identity: Identity) -> DeliveryActor:
    return DeliveryActor(
        role=identity.role,
        user_id=identity.user_id,
        tenant_id=identity.tenant_id,
    )


def _ensure_courier(identity: Identity) -> None:
    if identity.role != "courier":
        raise ProblemError(
            403,
            "Forbidden",
            detail="deliveries are available to couriers only",
        )


@router.get("/deliveries", response_model=DeliveryPageDTO)
async def list_deliveries(
    request: Request,
    identity: Annotated[Identity, Depends(get_identity)],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
    courier_id: Annotated[UUID | None, Query(alias="courierId")] = None,
    status: Annotated[DeliveryStatusFilter | None, Query()] = None,
) -> DeliveryPageDTO:
    """Paginated list of the courier's own deliveries."""
    _ensure_courier(identity)
    # Contract (core-read-api §2.7): an explicitly passed courierId must
    # match the authenticated identity. The effective filter is still forced
    # from identity in the handler.
    if courier_id is not None and courier_id != identity.user_id:
        raise ProblemError(
            403,
            "Forbidden",
            detail="courierId does not match the authenticated user",
        )
    try:
        page_result = await _handlers(request).list_deliveries.handle(
            ListDeliveries(
                actor=_actor(identity),
                page=page,
                page_size=page_size,
                status=status,
            )
        )
    except AccessDeniedError as exc:
        raise ProblemError(
            403,
            "Forbidden",
            detail="deliveries are available to couriers only",
        ) from exc
    return DeliveryPageDTO.from_page(page_result)


@router.get("/deliveries/{deliveryId}", response_model=DeliveryDTO)
async def get_delivery(
    request: Request,
    delivery_id: Annotated[UUID, Path(alias="deliveryId")],
    identity: Annotated[Identity, Depends(get_identity)],
) -> DeliveryDTO:
    """One delivery owned by the authenticated courier."""
    _ensure_courier(identity)
    try:
        delivery = await _handlers(request).get_delivery.handle(
            GetDelivery(actor=_actor(identity), delivery_id=delivery_id)
        )
    except DeliveryNotFoundError as exc:
        raise ProblemError(404, "Not Found", detail="delivery not found") from exc
    except AccessDeniedError as exc:
        raise ProblemError(
            403,
            "Forbidden",
            detail="delivery is not accessible to the current user",
        ) from exc
    return DeliveryDTO.from_delivery(delivery)
