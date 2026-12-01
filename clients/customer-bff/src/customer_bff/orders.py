from __future__ import annotations

import asyncio
from typing import Annotated, Any, cast
from uuid import UUID, uuid4

import structlog
from fastapi import APIRouter, Depends, Header, Request
from pydantic import ValidationError

from bff_kit import (
    CommandProducer,
    CoreClient,
    EventEnvelope,
    Identity,
    ProblemError,
    message_id_from_idempotency_key,
    order_id_from_idempotency_key,
    require_capability,
)
from customer_bff.schemas import (
    CatalogItem,
    CreateOrderItem,
    CreateOrderRequest,
    OrderAccepted,
)

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/customer", tags=["Customer"])

_ORDER_CREATE = "orders.order.create"
_ORDER_CREATE_TOPIC = "orders.commands.create.v1"
_PRODUCER_NAME = "customer-bff"
_MAX_CONCURRENT_PRODUCT_READS = 10
_MAX_QUANTITY_PER_ITEM = 1000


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
    """Map core 5xx to BFF 503, preserve 404/409/504 semantics."""
    if exc.status == 504:
        return exc
    if exc.status >= 500:
        return ProblemError(
            503,
            "Service Unavailable",
            detail="core read API is unavailable",
        )
    return exc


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
