"""Seller order endpoints: own orders via core read API, shipping via Kafka."""

from __future__ import annotations

from typing import Annotated, Any, Literal, cast
from uuid import UUID, uuid4

import structlog
from fastapi import APIRouter, Depends, Header, Path, Query, Request
from pydantic import BaseModel, ValidationError

from bff_kit import (
    CommandProducer,
    CoreClient,
    EventEnvelope,
    Identity,
    ProblemError,
    message_id_from_idempotency_key,
    require_capability,
)
from seller_bff.schemas import SellerOrder, SellerOrderPage, ShipAccepted

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/seller", tags=["Seller"])

_ORDER_READ = "orders.order.read.own"
_ORDER_SHIP = "orders.order.ship.own"
_SHIP_TOPIC = "orders.commands.ship.v1"
_SHIP_TYPE = "orders.commands.ship"
_PRODUCER_NAME = "seller-bff"

OrderStatusFilter = Literal["new", "partially_shipped", "shipped", "delivered"]


def _core(request: Request) -> CoreClient:
    core = getattr(request.app.state, "core", None)
    if core is None:
        raise ProblemError(
            503,
            "Service Unavailable",
            detail="core read API is not configured",
        )
    return cast(CoreClient, core)


def _producer(request: Request) -> CommandProducer:
    producer = getattr(request.app.state, "producer", None)
    if producer is None:
        raise ProblemError(
            503,
            "Service Unavailable",
            detail="order command producer is not configured",
        )
    return cast(CommandProducer, producer)


def _request_id(request: Request) -> str | None:
    request_id = getattr(request.state, "request_id", None)
    return request_id if isinstance(request_id, str) else None


def _upstream_problem(exc: ProblemError) -> ProblemError:
    """Map core errors to BFF semantics.

    ``403``/``404`` and ``504`` keep their meaning; any other core 5xx becomes
    ``503``; everything else (unexpected 4xx, malformed upstream) is ``502``.

    ``401`` is deliberately not passed through: the BFF is the authentication
    boundary, so a missing/invalid gateway identity is already answered with
    ``401`` by ``require_capability``. An upstream ``401`` therefore means the
    BFF->core identity forwarding is broken (a server-side fault), which is a
    ``502``, not a client authentication error.
    """
    if exc.status in {403, 404, 504}:
        return exc
    if exc.status >= 500:
        return ProblemError(
            503,
            "Service Unavailable",
            detail="core read API is unavailable",
        )
    # Includes upstream 401: see the docstring.
    return ProblemError(
        502,
        "Bad Gateway",
        detail="core read API returned an unexpected response",
    )


async def _get(
    request: Request,
    path: str,
    *,
    identity: Identity,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    try:
        return await _core(request).get(
            path,
            identity=identity,
            params=params,
            request_id=_request_id(request),
        )
    except ProblemError as exc:
        raise _upstream_problem(exc) from exc


def _validate[T: BaseModel](model: type[T], data: dict[str, Any]) -> T:
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        raise ProblemError(
            502,
            "Bad Gateway",
            detail="core returned an invalid response",
        ) from exc


@router.get("/orders", response_model=SellerOrderPage)
async def list_seller_orders(
    request: Request,
    identity: Annotated[Identity, Depends(require_capability(_ORDER_READ))],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
    status: Annotated[OrderStatusFilter | None, Query()] = None,
) -> SellerOrderPage:
    """Paginated list of orders containing the seller's items."""
    params: dict[str, Any] = {
        "page": page,
        "pageSize": page_size,
        "sellerId": str(identity.user_id),
    }
    if status is not None:
        params["status"] = status

    data = await _get(request, "/api/v1/orders", identity=identity, params=params)
    return _validate(SellerOrderPage, data)


@router.get("/orders/{orderId}", response_model=SellerOrder)
async def get_seller_order(
    request: Request,
    order_id: Annotated[UUID, Path(alias="orderId")],
    identity: Annotated[Identity, Depends(require_capability(_ORDER_READ))],
) -> SellerOrder:
    """One order with only the seller's items; 403/404 come from core."""
    data = await _get(
        request,
        f"/api/v1/orders/{order_id}",
        identity=identity,
    )
    return _validate(SellerOrder, data)


@router.post("/orders/{orderId}/ship", response_model=ShipAccepted, status_code=202)
async def ship_order(
    request: Request,
    order_id: Annotated[UUID, Path(alias="orderId")],
    identity: Annotated[Identity, Depends(require_capability(_ORDER_SHIP))],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ShipAccepted:
    """Publish a ship command once the seller can see the order in core."""
    if idempotency_key is None:
        raise ProblemError(
            400,
            "Bad Request",
            detail="Idempotency-Key header is required",
        )
    message_id = message_id_from_idempotency_key(idempotency_key)

    # Pre-flight: core enforces visibility and existence. The body is
    # validated too, so a malformed upstream answer is a 502 and never
    # results in a published command.
    preflight = await _get(
        request,
        f"/api/v1/orders/{order_id}",
        identity=identity,
    )
    _validate(SellerOrder, preflight)

    correlation_id = uuid4()
    envelope = EventEnvelope.new(
        type=_SHIP_TYPE,
        producer=_PRODUCER_NAME,
        payload={
            "orderId": str(order_id),
            "sellerId": str(identity.user_id),
        },
        message_id=message_id,
        correlation_id=correlation_id,
        tenant_id=identity.tenant_id,
        capabilities=[_ORDER_SHIP],
    )

    try:
        await _producer(request).send(
            _SHIP_TOPIC,
            key=str(order_id),
            envelope=envelope,
        )
    except Exception as exc:
        log.exception(
            "seller_order_ship_publish_failed",
            order_id=str(order_id),
            seller_id=str(identity.user_id),
            message_id=str(message_id),
            correlation_id=str(correlation_id),
        )
        raise ProblemError(
            503,
            "Service Unavailable",
            detail="order command could not be published",
        ) from exc

    log.info(
        "seller_order_ship_accepted",
        order_id=str(order_id),
        seller_id=str(identity.user_id),
        message_id=str(message_id),
        correlation_id=str(correlation_id),
    )
    return ShipAccepted(
        order_id=order_id,
        status_url=f"/seller/orders/{order_id}",
    )
