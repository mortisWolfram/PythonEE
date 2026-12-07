"""Read-side response DTOs (wire format: camelCase).

Shapes mirror ``bff-openapi.yaml``: ``Order``/``OrderPage`` for customers and
``SellerOrder``/``SellerOrderPage`` for sellers. The seller variant omits all
customer PII and the order total, and only contains the seller's own items.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from modules.orders.application.queries import OrderPage
from modules.orders.application.status_mapping import to_wire
from modules.orders.domain.entities import Order, OrderItem
from modules.orders.domain.value_objects import Money, OrderStatus, SellerId


class MoneyDTO(BaseModel):
    model_config = ConfigDict(frozen=True)

    amount: str
    currency: str

    @classmethod
    def from_money(cls, money: Money) -> MoneyDTO:
        return cls(amount=f"{money.amount:.2f}", currency=money.currency)


class OrderItemDTO(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True)

    product_id: UUID = Field(alias="productId")
    seller_id: UUID = Field(alias="sellerId")
    name: str
    quantity: int
    unit_price: MoneyDTO = Field(alias="unitPrice")
    shipped: bool

    @classmethod
    def from_item(cls, item: OrderItem) -> OrderItemDTO:
        return cls(
            product_id=item.product_id.value,
            seller_id=item.seller_id.value,
            name=item.name.value,
            quantity=item.quantity,
            unit_price=MoneyDTO.from_money(item.unit_price),
            shipped=item.shipped,
        )


class OrderDTO(BaseModel):
    """Customer view: the full order including delivery data and PII."""

    model_config = ConfigDict(frozen=True, populate_by_name=True)

    order_id: UUID = Field(alias="orderId")
    customer_id: UUID = Field(alias="customerId")
    status: str
    items: list[OrderItemDTO]
    total_amount: MoneyDTO = Field(alias="totalAmount")
    delivery_address: dict[str, object] = Field(alias="deliveryAddress")
    recipient: dict[str, str]
    created_at: datetime = Field(alias="createdAt")
    shipped_at: datetime | None = Field(default=None, alias="shippedAt")
    delivered_at: datetime | None = Field(default=None, alias="deliveredAt")
    version: int

    @classmethod
    def from_order(cls, order: Order) -> OrderDTO:
        return cls(
            order_id=order.id.value,
            customer_id=order.customer_id.value,
            status=to_wire(order.status),
            items=[OrderItemDTO.from_item(item) for item in order.items],
            total_amount=MoneyDTO.from_money(order.total_amount()),
            delivery_address=order.delivery_address.to_dict(),
            recipient=order.recipient.to_dict(),
            created_at=order.created_at,
            shipped_at=order.shipped_at,
            delivered_at=order.delivered_at,
            version=order.version,
        )


class SellerOrderItemDTO(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True)

    product_id: UUID = Field(alias="productId")
    name: str
    quantity: int
    unit_price: MoneyDTO = Field(alias="unitPrice")
    shipped: bool

    @classmethod
    def from_item(cls, item: OrderItem) -> SellerOrderItemDTO:
        return cls(
            product_id=item.product_id.value,
            name=item.name.value,
            quantity=item.quantity,
            unit_price=MoneyDTO.from_money(item.unit_price),
            shipped=item.shipped,
        )


class SellerOrderDTO(BaseModel):
    """Seller view: own items only, no customer PII and no order total.

    ``shippedAt`` is order-level: it is set when the order's items are
    shipped. Per-seller shipment timestamps are deferred to Phase 5; the
    per-item ``shipped`` flag is the only per-seller signal in this phase.
    """

    model_config = ConfigDict(frozen=True, populate_by_name=True)

    order_id: UUID = Field(alias="orderId")
    status: str
    items: list[SellerOrderItemDTO]
    created_at: datetime = Field(alias="createdAt")
    shipped_at: datetime | None = Field(default=None, alias="shippedAt")
    delivered_at: datetime | None = Field(default=None, alias="deliveredAt")
    version: int

    @classmethod
    def from_order(cls, order: Order, seller_id: SellerId) -> SellerOrderDTO:
        return cls(
            order_id=order.id.value,
            status=to_wire(order.status),
            items=[
                SellerOrderItemDTO.from_item(item)
                for item in order.items
                if item.seller_id == seller_id
            ],
            created_at=order.created_at,
            shipped_at=order.shipped_at,
            delivered_at=order.delivered_at,
            version=order.version,
        )


def _changed_at(order: Order) -> datetime:
    """Approximate moment of the last status change (P0 heuristic).

    ``partially_shipped`` does not set ``shipped_at`` (only a full ship does),
    so it falls back to ``created_at``. Unexpected ``None`` timestamps also
    fall back to ``created_at`` instead of failing.
    """
    if order.status is OrderStatus.DELIVERED:
        return order.delivered_at or order.created_at
    if order.status in (OrderStatus.SHIPPED, OrderStatus.PARTIALLY_SHIPPED):
        return order.shipped_at or order.created_at
    return order.created_at


class OrderStatusDTO(BaseModel):
    """Lightweight order snapshot used by the SSE handshake (§2.5)."""

    model_config = ConfigDict(frozen=True, populate_by_name=True)

    order_id: UUID = Field(alias="orderId")
    status: str
    version: int
    changed_at: datetime = Field(alias="changedAt")

    @classmethod
    def from_order(cls, order: Order) -> OrderStatusDTO:
        return cls(
            order_id=order.id.value,
            status=to_wire(order.status),
            version=order.version,
            changed_at=_changed_at(order),
        )


class OrderPageDTO(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True)

    items: list[OrderDTO]
    page: int = Field(ge=1)
    page_size: int = Field(alias="pageSize", ge=1, le=100)
    total: int = Field(ge=0)

    @classmethod
    def from_page(cls, page: OrderPage) -> OrderPageDTO:
        return cls(
            items=[OrderDTO.from_order(order) for order in page.items],
            page=page.page,
            page_size=page.page_size,
            total=page.total,
        )


class SellerOrderPageDTO(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True)

    items: list[SellerOrderDTO]
    page: int = Field(ge=1)
    page_size: int = Field(alias="pageSize", ge=1, le=100)
    total: int = Field(ge=0)

    @classmethod
    def from_page(cls, page: OrderPage, seller_id: SellerId) -> SellerOrderPageDTO:
        return cls(
            items=[
                SellerOrderDTO.from_order(order, seller_id) for order in page.items
            ],
            page=page.page,
            page_size=page.page_size,
            total=page.total,
        )
