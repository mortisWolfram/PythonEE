from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Annotated, Any, Literal, cast
from uuid import UUID, uuid4

import structlog
from fastapi import APIRouter, Depends, Header, Path, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ValidationError

from bff_kit import (
    CommandProducer,
    CoreClient,
    EventEnvelope,
    Identity,
    ProblemError,
    ServerSentEvent,
    message_id_from_idempotency_key,
    order_id_from_idempotency_key,
    require_capability,
)
from customer_bff.realtime import HubKey, OrderStatusHub
from customer_bff.schemas import (
    CatalogItem,
    CreateOrderItem,
    CreateOrderRequest,
    Order,
    OrderAccepted,
    OrderPage,
    OrderStatusEvent,
    OrderStatusSnapshot,
)

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/customer", tags=["Customer"])

_ORDER_CREATE = "orders.order.create"
_ORDER_READ = "orders.order.read.own"
_ORDER_CREATE_TOPIC = "orders.commands.create.v1"
_PRODUCER_NAME = "customer-bff"
_MAX_CONCURRENT_PRODUCT_READS = 10
_MAX_QUANTITY_PER_ITEM = 1000
_STREAM_HEARTBEAT_S = 15.0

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


def _hub(request: Request) -> OrderStatusHub:
    hub = getattr(request.app.state, "order_status_hub", None)
    if hub is None:
        raise ProblemError(
            503,
            "Service Unavailable",
            detail="order status hub is not configured",
        )
    return cast(OrderStatusHub, hub)


def _parse_last_event_id(value: str | None) -> int | None:
    """Parse ``Last-Event-ID``; anything that is not a positive version is ignored."""
    if value is None:
        return None
    try:
        parsed = int(value)
    except ValueError:
        return None
    return parsed if parsed >= 1 else None


def _normalize_items(items: list[CreateOrderItem]) -> dict[UUID, int]:
    """Merge duplicate product ids, summing quantities (order is preserved)."""
    merged: dict[UUID, int] = {}
    for item in items:
        total = merged.get(item.product_id, 0) + item.quantity
        if total > _MAX_QUANTITY_PER_ITEM:
            raise ProblemError(
                422,
                "Unprocessable Entity",
                detail=(
                    f"quantity for product {item.product_id} exceeds "
                    f"{_MAX_QUANTITY_PER_ITEM}"
                ),
            )
        merged[item.product_id] = total
    return merged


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
    return ProblemError(
        502,
        "Bad Gateway",
        detail="core read API returned an unexpected response",
    )


def _validate[T: BaseModel](model: type[T], data: dict[str, Any]) -> T:
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        raise ProblemError(
            502,
            "Bad Gateway",
            detail="core returned an invalid response",
        ) from exc


async def _fetch_catalog_items(
    core: CoreClient,
    product_ids: list[UUID],
    *,
    identity: Identity,
    request_id: str | None,
) -> dict[UUID, CatalogItem]:
    semaphore = asyncio.Semaphore(_MAX_CONCURRENT_PRODUCT_READS)

    async def fetch(product_id: UUID) -> dict[str, Any]:
        async with semaphore:
            return await core.get(
                f"/api/v1/catalog/products/{product_id}",
                identity=identity,
                request_id=request_id,
            )

    results = await asyncio.gather(
        *(fetch(product_id) for product_id in product_ids),
        return_exceptions=True,
    )

    items: dict[UUID, CatalogItem] = {}
    for product_id, result in zip(product_ids, results, strict=True):
        if isinstance(result, BaseException):
            if isinstance(result, ProblemError):
                raise _upstream_problem(result) from result
            raise result
        try:
            items[product_id] = CatalogItem.model_validate(result)
        except ValidationError as exc:
            raise ProblemError(
                502,
                "Bad Gateway",
                detail="core returned an invalid catalog item",
            ) from exc
    return items


@router.post("/orders", response_model=OrderAccepted, status_code=202)
async def create_order(
    request: Request,
    payload: CreateOrderRequest,
    identity: Annotated[Identity, Depends(require_capability(_ORDER_CREATE))],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> OrderAccepted:
    """Accept a checkout, pre-validate it against the catalog, publish a command."""
    if idempotency_key is None:
        raise ProblemError(
            400,
            "Bad Request",
            detail="Idempotency-Key header is required",
        )
    message_id = message_id_from_idempotency_key(idempotency_key)
    order_id = order_id_from_idempotency_key(message_id)
    merged_items = _normalize_items(payload.items)

    catalog_items = await _fetch_catalog_items(
        _core(request),
        list(merged_items),
        identity=identity,
        request_id=_request_id(request),
    )

    currency: str | None = None
    for product_id, quantity in merged_items.items():
        product = catalog_items[product_id]
        if product.available_quantity < quantity:
            raise ProblemError(
                409,
                "Conflict",
                detail=f"insufficient quantity for product {product_id}",
            )
        if currency is None:
            currency = product.price.currency
        elif product.price.currency != currency:
            raise ProblemError(
                409,
                "Conflict",
                detail="order items use different currencies",
            )

    command_payload: dict[str, Any] = {
        "orderId": str(order_id),
        "customerId": str(identity.user_id),
        "items": [
            {"productId": str(product_id), "quantity": quantity}
            for product_id, quantity in merged_items.items()
        ],
        "deliveryAddress": payload.delivery_address.model_dump(
            by_alias=True, exclude_none=True
        ),
        "recipient": payload.recipient.model_dump(by_alias=True, exclude_none=True),
    }
    if payload.comment is not None:
        command_payload["comment"] = payload.comment

    correlation_id = uuid4()
    envelope = EventEnvelope.new(
        type="orders.commands.create",
        producer=_PRODUCER_NAME,
        payload=command_payload,
        message_id=message_id,
        correlation_id=correlation_id,
        tenant_id=identity.tenant_id,
        capabilities=[_ORDER_CREATE],
    )

    try:
        await _producer(request).send(
            _ORDER_CREATE_TOPIC,
            key=str(order_id),
            envelope=envelope,
        )
    except Exception as exc:
        log.exception(
            "order_create_publish_failed",
            order_id=str(order_id),
            message_id=str(message_id),
            correlation_id=str(correlation_id),
        )
        raise ProblemError(
            503,
            "Service Unavailable",
            detail="order command could not be published",
        ) from exc

    log.info(
        "order_checkout_accepted",
        order_id=str(order_id),
        message_id=str(message_id),
        correlation_id=str(correlation_id),
        items_count=len(merged_items),
    )

    return OrderAccepted(
        order_id=order_id,
        status_url=f"/customer/orders/{order_id}",
    )


@router.get("/orders", response_model=OrderPage)
async def list_customer_orders(
    request: Request,
    identity: Annotated[Identity, Depends(require_capability(_ORDER_READ))],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
    status: Annotated[OrderStatusFilter | None, Query()] = None,
) -> OrderPage:
    """Paginated list of the caller's own orders."""
    params: dict[str, Any] = {
        "page": page,
        "pageSize": page_size,
        "customerId": str(identity.user_id),
    }
    if status is not None:
        params["status"] = status
    try:
        data = await _core(request).get(
            "/api/v1/orders",
            identity=identity,
            params=params,
            request_id=_request_id(request),
        )
    except ProblemError as exc:
        raise _upstream_problem(exc) from exc
    return _validate(OrderPage, data)


@router.get("/orders/{orderId}", response_model=Order)
async def get_order(
    request: Request,
    order_id: Annotated[UUID, Path(alias="orderId")],
    identity: Annotated[Identity, Depends(require_capability(_ORDER_READ))],
) -> Order:
    """Read one customer order; ``403``/``404`` come from core."""
    try:
        data = await _core(request).get(
            f"/api/v1/orders/{order_id}",
            identity=identity,
            request_id=_request_id(request),
        )
    except ProblemError as exc:
        raise _upstream_problem(exc) from exc
    return _validate(Order, data)


@router.get("/orders/{orderId}/stream")
async def stream_order_status(
    request: Request,
    order_id: Annotated[UUID, Path(alias="orderId")],
    identity: Annotated[Identity, Depends(require_capability(_ORDER_READ))],
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
) -> StreamingResponse:
    """SSE stream: a snapshot frame followed by live status changes.

    The snapshot is fetched before the response starts so authorization and
    upstream errors (``403``/``404``/``502``/``503``) are still JSON problems.
    """
    hub = _hub(request)
    try:
        snapshot_data = await _core(request).get(
            f"/api/v1/orders/{order_id}/status",
            identity=identity,
            request_id=_request_id(request),
        )
    except ProblemError as exc:
        raise _upstream_problem(exc) from exc
    snapshot = _validate(OrderStatusSnapshot, snapshot_data)

    return StreamingResponse(
        _status_stream(
            hub,
            order_id=order_id,
            tenant_id=identity.tenant_id,
            snapshot=snapshot,
            last_event_id=_parse_last_event_id(last_event_id),
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


def _encode_status(frame: OrderStatusEvent) -> str:
    data = json.dumps(
        frame.model_dump(mode="json", by_alias=True, exclude_none=True),
        separators=(",", ":"),
    )
    return ServerSentEvent(event="status", id=str(frame.version), data=data).encode()


async def _status_stream(
    hub: OrderStatusHub,
    *,
    order_id: UUID,
    tenant_id: str | None,
    snapshot: OrderStatusSnapshot,
    last_event_id: int | None,
    heartbeat_s: float = _STREAM_HEARTBEAT_S,
) -> AsyncIterator[str]:
    """Yield the snapshot (unless already seen) then live frames until closed."""
    sent = snapshot.version
    key: HubKey = (tenant_id or "", str(order_id))

    # Subscribe before the first yield so no event published right after the
    # client starts reading can be missed.
    async with hub.subscribe(key) as queue:
        if last_event_id is None or snapshot.version > last_event_id:
            yield _encode_status(
                OrderStatusEvent(
                    order_id=snapshot.order_id,
                    status=snapshot.status,
                    changed_at=snapshot.changed_at,
                    version=snapshot.version,
                )
            )

        while True:
            try:
                frame = await asyncio.wait_for(queue.get(), timeout=heartbeat_s)
            except TimeoutError:
                yield ": ping\n\n"
                continue

            if frame is None:
                return
            if frame.version <= sent:
                continue
            sent = frame.version
            yield _encode_status(frame)
