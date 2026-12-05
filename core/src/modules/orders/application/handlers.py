from __future__ import annotations

from collections.abc import Callable
from uuid import UUID

import structlog
from sqlalchemy.exc import IntegrityError

from modules.orders.application.commands import (
    CompleteOrderDelivery,
    CreateOrder,
    CreateOrderItemInput,
    ShipOrder,
)
from modules.orders.application.exceptions import (
    CurrencyMismatchError,
    InsufficientStockError,
    ProductNotFoundError,
)
from modules.orders.application.outbox import to_outbox
from modules.orders.application.ports import ProductCatalogPort
from modules.orders.application.unit_of_work import OrderUnitOfWork
from modules.orders.domain.entities import Order, OrderItem
from modules.orders.domain.exceptions import (
    CannotDeliverOrderError,
    EmptyOrderError,
    InvalidOrderItemError,
    OrderNotFoundError,
)
from modules.orders.domain.value_objects import (
    CustomerId,
    Money,
    OrderId,
    OrderStatus,
    ProductId,
    ProductName,
    SellerId,
)
from shared.application.command_handler import CommandHandler

log = structlog.get_logger(__name__)

MAX_QUANTITY_PER_ITEM = 1000


def merge_by_product_id(
    items: tuple[CreateOrderItemInput, ...],
) -> tuple[CreateOrderItemInput, ...]:
    """Merge duplicate product ids, summing quantities.

    Raises ``InvalidOrderItemError`` for non-positive quantities or when the
    merged quantity of a single product exceeds the allowed maximum.
    """
    merged: dict[UUID, int] = {}
    for item in items:
        if item.quantity <= 0:
            raise InvalidOrderItemError(f"quantity must be > 0, got {item.quantity}")
        total = merged.get(item.product_id, 0) + item.quantity
        if total > MAX_QUANTITY_PER_ITEM:
            raise InvalidOrderItemError(
                f"quantity for product {item.product_id} exceeds "
                f"{MAX_QUANTITY_PER_ITEM}"
            )
        merged[item.product_id] = total
    return tuple(
        CreateOrderItemInput(product_id=product_id, quantity=quantity)
        for product_id, quantity in merged.items()
    )


class CreateOrderHandler(CommandHandler[CreateOrder]):
    def __init__(
        self,
        uow_factory: Callable[[], OrderUnitOfWork],
        catalog: ProductCatalogPort,
    ) -> None:
        self._uow_factory = uow_factory
        self._catalog = catalog

    async def handle(self, command: CreateOrder) -> None:
        items = merge_by_product_id(command.items)
        if not items:
            raise EmptyOrderError("order must contain at least one item")

        snapshots = await self._catalog.get_many(
            tuple(item.product_id for item in items),
            command.tenant_id,
        )

        order_items: list[OrderItem] = []
        currency: str | None = None
        for item in items:
            product = snapshots.get(item.product_id)
            if product is None:
                raise ProductNotFoundError(str(item.product_id))
            if product.available_quantity < item.quantity:
                raise InsufficientStockError(
                    f"product {item.product_id} has only "
                    f"{product.available_quantity} in stock"
                )
            if currency is None:
                currency = product.currency
            elif product.currency != currency:
                raise CurrencyMismatchError(
                    f"order mixes {currency} and {product.currency}"
                )

            order_items.append(
                OrderItem(
                    product_id=ProductId(item.product_id),
                    seller_id=SellerId(product.seller_id),
                    name=ProductName(product.name),
                    quantity=item.quantity,
                    unit_price=Money(product.unit_price, product.currency),
                )
            )

        order = Order.create(
            order_id=OrderId(command.order_id),
            customer_id=CustomerId(command.customer_id),
            items=order_items,
            delivery_address=command.delivery_address,
            recipient=command.recipient,
            comment=command.comment,
            tenant_id=command.tenant_id,
        )

        async with self._uow_factory() as uow:
            if await uow.orders.get(OrderId(command.order_id)) is not None:
                log.info(
                    "order_create_duplicate_skipped",
                    order_id=str(command.order_id),
                    message_id=str(command.message_id),
                    correlation_id=str(command.correlation_id),
                )
                return

            try:
                await uow.orders.add(order)
                for event in order.pull_events():
                    await uow.outbox.add(
                        to_outbox(
                            event,
                            aggregate_id=str(order.id.value),
                            correlation_id=command.correlation_id,
                            causation_id=command.message_id,
                            tenant_id=command.tenant_id,
                        )
                    )
                await uow.commit()
            except IntegrityError:
                # Unique order_id conflict: a concurrent handler won the race.
                await uow.rollback()
                async with self._uow_factory() as check_uow:
                    existing = await check_uow.orders.get(OrderId(command.order_id))
                if existing is None:
                    raise
                log.info(
                    "order_create_duplicate_skipped",
                    order_id=str(command.order_id),
                    message_id=str(command.message_id),
                    correlation_id=str(command.correlation_id),
                )
                return

        log.info(
            "order_created",
            order_id=str(order.id.value),
            message_id=str(command.message_id),
            correlation_id=str(command.correlation_id),
            items_count=len(order_items),
        )


class ShipOrderHandler(CommandHandler[ShipOrder]):
    def __init__(self, uow_factory: Callable[[], OrderUnitOfWork]) -> None:
        self._uow_factory = uow_factory

    async def handle(self, command: ShipOrder) -> None:
        async with self._uow_factory() as uow:
            order = await uow.orders.get_for_update(OrderId(command.order_id))
            if order is None:
                raise OrderNotFoundError(str(command.order_id))

            order.ship(SellerId(command.seller_id))
            await uow.orders.update(order)

            for event in order.pull_events():
                await uow.outbox.add(
                    to_outbox(
                        event,
                        aggregate_id=str(order.id.value),
                        correlation_id=command.correlation_id,
                        causation_id=command.message_id,
                        tenant_id=command.tenant_id,
                    )
                )
            await uow.commit()

        log.info(
            "order_shipped",
            order_id=str(command.order_id),
            seller_id=str(command.seller_id),
            message_id=str(command.message_id),
            correlation_id=str(command.correlation_id),
        )


class OrderDeliveryCompletedHandler(CommandHandler[CompleteOrderDelivery]):
    """Translate a completed delivery into the ``delivered`` order status."""

    def __init__(self, uow_factory: Callable[[], OrderUnitOfWork]) -> None:
        self._uow_factory = uow_factory

    async def handle(self, command: CompleteOrderDelivery) -> None:
        async with self._uow_factory() as uow:
            order = await uow.orders.get_for_update(OrderId(command.order_id))
            if order is None:
                raise OrderNotFoundError(str(command.order_id))
            if order.tenant_id not in (None, command.tenant_id):
                # Do not leak the existence of another tenant's order.
                raise OrderNotFoundError(str(command.order_id))

            if order.status is OrderStatus.DELIVERED:
                log.info(
                    "order_delivery_duplicate",
                    order_id=str(command.order_id),
                    message_id=str(command.message_id),
                    correlation_id=str(command.correlation_id),
                )
                return
            if order.status is not OrderStatus.SHIPPED:
                raise CannotDeliverOrderError(
                    f"order {command.order_id} is not shipped "
                    f"(status={order.status})"
                )

            order.deliver(command.courier_id, command.delivered_at)
            await uow.orders.update(order)

            for event in order.pull_events():
                await uow.outbox.add(
                    to_outbox(
                        event,
                        aggregate_id=str(order.id.value),
                        correlation_id=command.correlation_id,
                        causation_id=command.message_id,
                        tenant_id=command.tenant_id,
                    )
                )
            await uow.commit()

        log.info(
            "order_delivered",
            order_id=str(command.order_id),
            courier_id=str(command.courier_id),
            message_id=str(command.message_id),
            correlation_id=str(command.correlation_id),
        )
