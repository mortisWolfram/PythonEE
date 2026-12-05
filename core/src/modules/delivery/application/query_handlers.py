from __future__ import annotations

from collections.abc import Callable

from modules.delivery.application.queries import (
    DeliveryPage,
    GetDelivery,
    ListDeliveries,
)
from modules.delivery.application.unit_of_work import DeliveryUnitOfWork
from modules.delivery.domain.entities import Delivery
from modules.delivery.domain.exceptions import (
    AccessDeniedError,
    DeliveryNotFoundError,
)
from modules.delivery.domain.value_objects import (
    CourierId,
    DeliveryId,
    DeliveryStatus,
)
from shared.application.query_handler import QueryHandler

_COURIER_ONLY = "deliveries are available to couriers only"


class ListDeliveriesHandler(QueryHandler[ListDeliveries, DeliveryPage]):
    def __init__(self, uow_factory: Callable[[], DeliveryUnitOfWork]) -> None:
        self._uow_factory = uow_factory

    async def handle(self, query: ListDeliveries) -> DeliveryPage:
        actor = query.actor
        if actor.role != "courier":
            raise AccessDeniedError(_COURIER_ONLY)

        status = DeliveryStatus(query.status) if query.status is not None else None

        async with self._uow_factory() as uow:
            items, total = await uow.deliveries.list_page(
                page=query.page,
                page_size=query.page_size,
                courier_id=CourierId(actor.user_id),
                status=status,
                tenant_id=actor.tenant_id,
            )
        return DeliveryPage(
            items=items,
            page=query.page,
            page_size=query.page_size,
            total=total,
        )


class GetDeliveryHandler(QueryHandler[GetDelivery, Delivery]):
    def __init__(self, uow_factory: Callable[[], DeliveryUnitOfWork]) -> None:
        self._uow_factory = uow_factory

    async def handle(self, query: GetDelivery) -> Delivery:
        actor = query.actor
        if actor.role != "courier":
            raise AccessDeniedError(_COURIER_ONLY)

        async with self._uow_factory() as uow:
            delivery = await uow.deliveries.get(DeliveryId(query.delivery_id))

        if delivery is None:
            raise DeliveryNotFoundError(str(query.delivery_id))
        if actor.tenant_id is not None and delivery.tenant_id not in (
            None,
            actor.tenant_id,
        ):
            # Do not leak the existence of another tenant's delivery.
            raise DeliveryNotFoundError(str(query.delivery_id))
        if delivery.courier_id != CourierId(actor.user_id):
            raise AccessDeniedError("delivery is assigned to another courier")
        return delivery
