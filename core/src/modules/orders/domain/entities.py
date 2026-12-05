from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from modules.orders.domain.events import (
    OrderPlaced,
    OrderPlacedItem,
    OrderShipped,
    OrderStatusChanged,
)
from modules.orders.domain.exceptions import (
    AccessDeniedError,
    CannotDeliverOrderError,
    CannotShipOrderError,
    EmptyOrderError,
    InvalidOrderCommentError,
    InvalidOrderItemError,
)
from modules.orders.domain.value_objects import (
    CustomerId,
    DeliveryAddress,
    Money,
    OrderId,
    OrderStatus,
    ProductId,
    ProductName,
    Recipient,
    SellerId,
)
from shared.domain.aggregate_root import AggregateRoot

MAX_COMMENT_LENGTH = 1000


@dataclass(eq=False)
class OrderItem:
    """Line inside the Order aggregate.

    Not an entity with its own lifecycle - its identity is (order_id, product_id)
    and it lives only inside the aggregate boundary (see ADR-0002).
    """

    product_id: ProductId
    seller_id: SellerId
    name: ProductName
    quantity: int
    unit_price: Money
    shipped: bool = False

    def __post_init__(self) -> None:
        if self.quantity <= 0:
            raise InvalidOrderItemError(f"quantity must be > 0, got {self.quantity}")

    def line_total(self) -> Money:
        return self.unit_price * self.quantity

    def mark_shipped(self) -> None:
        self.shipped = True


class Order(AggregateRoot[OrderId]):
    """Order aggregate root.

    Shipping is per-seller: each ``ship(seller_id)`` call marks only items
    belonging to that seller. ``status`` becomes ``SHIPPED`` only when every
    item is shipped; otherwise ``PARTIALLY_SHIPPED``.

    Delivery address and recipient are snapshots taken at checkout: later
    catalog/address-book changes never mutate an existing order.
    """

    def __init__(
        self,
        *,
        id: OrderId,
        customer_id: CustomerId,
        items: list[OrderItem],
        status: OrderStatus,
        created_at: datetime,
        delivery_address: DeliveryAddress,
        recipient: Recipient,
        comment: str | None = None,
        shipped_at: datetime | None = None,
        delivered_at: datetime | None = None,
        tenant_id: str | None = None,
        version: int = 1,
    ) -> None:
        super().__init__()
        self.id = id
        self.customer_id = customer_id
        self.items = items
        self.status = status
        self.created_at = created_at
        self.delivery_address = delivery_address
        self.recipient = recipient
        self.comment = comment
        self.shipped_at = shipped_at
        self.delivered_at = delivered_at
        self.tenant_id = tenant_id
        self.version = version

    @classmethod
    def create(
        cls,
        *,
        order_id: OrderId,
        customer_id: CustomerId,
        items: list[OrderItem],
        delivery_address: DeliveryAddress,
        recipient: Recipient,
        comment: str | None = None,
        tenant_id: str | None = None,
    ) -> Order:
        if not items:
            raise EmptyOrderError("order must contain at least one item")
        if comment is not None and len(comment) > MAX_COMMENT_LENGTH:
            raise InvalidOrderCommentError(
                f"comment must be at most {MAX_COMMENT_LENGTH} characters"
            )

        now = datetime.now(UTC)
        order = cls(
            id=order_id,
            customer_id=customer_id,
            items=items,
            status=OrderStatus.CREATED,
            created_at=now,
            delivery_address=delivery_address,
            recipient=recipient,
            comment=comment,
            delivered_at=None,
            tenant_id=tenant_id,
            version=1,
        )
        order._record(
            OrderPlaced(
                event_type="orders.events.order-placed",
                occurred_at=now,
                order_id=order.id,
                customer_id=customer_id,
                items=tuple(
                    OrderPlacedItem(
                        product_id=i.product_id,
                        seller_id=i.seller_id,
                        name=i.name,
                        quantity=i.quantity,
                        unit_price=i.unit_price,
                    )
                    for i in items
                ),
                total_amount=order.total_amount(),
                placed_at=now,
                delivery_address=delivery_address,
                recipient=recipient,
                comment=comment,
            )
        )
        return order

    def total_amount(self) -> Money:
        if not self.items:
            raise EmptyOrderError("order has no items")
        total = self.items[0].line_total()
        for item in self.items[1:]:
            total = total + item.line_total()
        return total

    def sellers(self) -> frozenset[SellerId]:
        return frozenset(i.seller_id for i in self.items)

    def ship(self, seller_id: SellerId) -> None:
        """Ship all items belonging to ``seller_id``.

        Raises ``AccessDeniedError`` if the seller has no items in this order.
        Raises ``CannotShipOrderError`` if every item of the seller is already
        shipped.
        """
        if seller_id not in self.sellers():
            raise AccessDeniedError(
                f"seller {seller_id} has no items in order {self.id}"
            )
        if self.status is OrderStatus.DELIVERED:
            raise CannotShipOrderError(
                f"order {self.id} is already delivered"
            )

        pending = [i for i in self.items if i.seller_id == seller_id and not i.shipped]
        if not pending:
            raise CannotShipOrderError(
                f"seller {seller_id} has no pending items in order {self.id}"
            )

        from_status = self.status
        now = datetime.now(UTC)
        for item in pending:
            item.mark_shipped()

        if all(i.shipped for i in self.items):
            self.status = OrderStatus.SHIPPED
            self.shipped_at = now
        else:
            self.status = OrderStatus.PARTIALLY_SHIPPED
        self.version += 1

        self._record(
            OrderShipped(
                event_type="orders.events.order-shipped",
                occurred_at=now,
                order_id=self.id,
                seller_id=seller_id,
                shipped_item_ids=tuple(i.product_id for i in pending),
                shipped_at=now,
                order_status=self.status,
            )
        )
        self._record(
            OrderStatusChanged(
                event_type="orders.events.order-status-changed",
                occurred_at=now,
                order_id=self.id,
                from_status=from_status,
                to_status=self.status,
                changed_at=now,
                changed_by_role="seller",
                changed_by_id=seller_id.value,
                reason="seller_shipped",
                version=self.version,
            )
        )

    def deliver(self, courier_id: UUID, delivered_at: datetime) -> bool:
        """Mark a shipped order as delivered (idempotent).

        Returns ``False`` when the order is already delivered, so a duplicate
        ``delivery.events.delivery-completed.v1`` delivery is a no-op.
        Raises ``CannotDeliverOrderError`` when the order was not shipped.
        """
        if self.status is OrderStatus.DELIVERED:
            return False
        if self.status is not OrderStatus.SHIPPED:
            raise CannotDeliverOrderError(
                f"cannot deliver order {self.id} in status {self.status}"
            )

        self.status = OrderStatus.DELIVERED
        self.delivered_at = delivered_at
        self.version += 1

        self._record(
            OrderStatusChanged(
                event_type="orders.events.order-status-changed",
                occurred_at=delivered_at,
                order_id=self.id,
                from_status=OrderStatus.SHIPPED,
                to_status=OrderStatus.DELIVERED,
                changed_at=delivered_at,
                changed_by_role="courier",
                changed_by_id=courier_id,
                reason="delivery_completed",
                version=self.version,
            )
        )
        return True
