from __future__ import annotations

from collections.abc import Callable

from modules.orders.application.queries import (
    GetOrder,
    ListOrders,
    OrderActor,
    OrderPage,
)
from modules.orders.application.status_mapping import to_db_filter
from modules.orders.application.unit_of_work import OrderUnitOfWork
from modules.orders.domain.entities import Order
from modules.orders.domain.exceptions import AccessDeniedError, OrderNotFoundError
from modules.orders.domain.value_objects import CustomerId, OrderId, SellerId
from shared.application.query_handler import QueryHandler

_COURIER_DENIED = "orders are not available to couriers directly"


class ListOrdersHandler(QueryHandler[ListOrders, OrderPage]):
    def __init__(self, uow_factory: Callable[[], OrderUnitOfWork]) -> None:
        self._uow_factory = uow_factory

    async def handle(self, query: ListOrders) -> OrderPage:
        customer_id, seller_id = _scope(query.actor)

        status = None
        if query.status is not None:
            status = to_db_filter(query.status)
            if status is None:
                # ``delivered`` has no internal status in this phase: the
                # correct answer is an empty page, not a filter-less list.
                return OrderPage(
                    items=[],
                    page=query.page,
                    page_size=query.page_size,
                    total=0,
                )

        async with self._uow_factory() as uow:
            items, total = await uow.orders.list_page(
                page=query.page,
                page_size=query.page_size,
                customer_id=customer_id,
                seller_id=seller_id,
                status=status,
                tenant_id=query.actor.tenant_id,
            )
        return OrderPage(
            items=items,
            page=query.page,
            page_size=query.page_size,
            total=total,
        )


class GetOrderHandler(QueryHandler[GetOrder, Order]):
    def __init__(self, uow_factory: Callable[[], OrderUnitOfWork]) -> None:
        self._uow_factory = uow_factory

    async def handle(self, query: GetOrder) -> Order:
        actor = query.actor
        if actor.role == "courier":
            raise AccessDeniedError(_COURIER_DENIED)

        async with self._uow_factory() as uow:
            order = await uow.orders.get(OrderId(query.order_id))

        if order is None:
            raise OrderNotFoundError(str(query.order_id))
        if actor.tenant_id is not None and order.tenant_id not in (
            None,
            actor.tenant_id,
        ):
            # Do not leak the existence of another tenant's order.
            raise OrderNotFoundError(str(query.order_id))

        if actor.role == "customer":
            if order.customer_id.value != actor.user_id:
                raise AccessDeniedError(
                    "order does not belong to the current customer"
                )
        elif actor.role == "seller":
            if not any(item.seller_id.value == actor.user_id for item in order.items):
                raise AccessDeniedError("seller has no items in this order")
        else:
            raise AccessDeniedError("orders are not available to this role")
        return order


def _scope(actor: OrderActor) -> tuple[CustomerId | None, SellerId | None]:
    """Force the owner filter from the actor's identity (never from input)."""
    if actor.role == "customer":
        return CustomerId(actor.user_id), None
    if actor.role == "seller":
        return None, SellerId(actor.user_id)
    raise AccessDeniedError(_COURIER_DENIED)
