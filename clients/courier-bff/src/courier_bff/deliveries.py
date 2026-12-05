"""Courier delivery endpoints: own deliveries via core read API, completion via Kafka."""

from __future__ import annotations

from typing import Annotated, Any, cast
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
from courier_bff.schemas import Delivery, DeliveryAccepted, DeliveryPage, DeliveryStatus

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/courier", tags=["Courier"])

_DELIVERY_READ = "delivery.delivery.read.own"
_DELIVERY_COMPLETE = "delivery.delivery.complete.own"
_MARK_DELIVERED_TOPIC = "delivery.commands.mark-delivered.v1"
_MARK_DELIVERED_TYPE = "delivery.commands.mark-delivered"
_PRODUCER_NAME = "courier-bff"

# Only these statuses may transition to ``delivered``.
_DELIVERABLE_STATUSES = ("assigned", "picked_up")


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
            detail="delivery command producer is not configured",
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


@router.get("/deliveries", response_model=DeliveryPage)
async def list_courier_deliveries(
    request: Request,
    identity: Annotated[Identity, Depends(require_capability(_DELIVERY_READ))],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
    status: Annotated[DeliveryStatus | None, Query()] = None,
) -> DeliveryPage:
    """Paginated list of the courier's own deliveries."""
    params: dict[str, Any] = {
        "page": page,
        "pageSize": page_size,
        "courierId": str(identity.user_id),
    }
    if status is not None:
        params["status"] = status

    data = await _get(request, "/api/v1/deliveries", identity=identity, params=params)
    return _validate(DeliveryPage, data)


@router.get("/deliveries/{deliveryId}", response_model=Delivery)
async def get_courier_delivery(
    request: Request,
    delivery_id: Annotated[UUID, Path(alias="deliveryId")],
    identity: Annotated[Identity, Depends(require_capability(_DELIVERY_READ))],
) -> Delivery:
    """One delivery owned by the courier; 403/404 come from core."""
    data = await _get(
        request,
        f"/api/v1/deliveries/{delivery_id}",
        identity=identity,
    )
    return _validate(Delivery, data)


@router.post(
    "/deliveries/{deliveryId}/delivered",
    response_model=DeliveryAccepted,
    status_code=202,
)
async def mark_delivery_delivered(
    request: Request,
    delivery_id: Annotated[UUID, Path(alias="deliveryId")],
    identity: Annotated[Identity, Depends(require_capability(_DELIVERY_COMPLETE))],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> DeliveryAccepted:
    """Publish a mark-delivered command once the courier can see the delivery."""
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
        f"/api/v1/deliveries/{delivery_id}",
        identity=identity,
    )
    delivery = _validate(Delivery, preflight)

    # Idempotent replay: the delivery was already completed, nothing to publish.
    if delivery.status == "delivered":
        return DeliveryAccepted(
            delivery_id=delivery_id,
            status_url=f"/courier/deliveries/{delivery_id}",
        )

    if delivery.status not in _DELIVERABLE_STATUSES:
        raise ProblemError(
            409,
            "Conflict",
            detail=(
                f"delivery {delivery_id} cannot be marked delivered "
                f"from status {delivery.status!r}"
            ),
        )

    correlation_id = uuid4()
    envelope = EventEnvelope.new(
        type=_MARK_DELIVERED_TYPE,
        producer=_PRODUCER_NAME,
        payload={
            "deliveryId": str(delivery_id),
            "courierId": str(identity.user_id),
        },
        message_id=message_id,
        correlation_id=correlation_id,
        tenant_id=identity.tenant_id,
        capabilities=[_DELIVERY_COMPLETE],
    )

    try:
        await _producer(request).send(
            _MARK_DELIVERED_TOPIC,
            key=str(delivery_id),
            envelope=envelope,
        )
    except Exception as exc:
        log.exception(
            "courier_delivery_mark_delivered_publish_failed",
            delivery_id=str(delivery_id),
            courier_id=str(identity.user_id),
            message_id=str(message_id),
            correlation_id=str(correlation_id),
        )
        raise ProblemError(
            503,
            "Service Unavailable",
            detail="delivery command could not be published",
        ) from exc

    log.info(
        "courier_delivery_mark_delivered_accepted",
        delivery_id=str(delivery_id),
        courier_id=str(identity.user_id),
        message_id=str(message_id),
        correlation_id=str(correlation_id),
    )
    return DeliveryAccepted(
        delivery_id=delivery_id,
        status_url=f"/courier/deliveries/{delivery_id}",
    )
