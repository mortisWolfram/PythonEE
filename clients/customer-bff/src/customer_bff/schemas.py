"""Public response models (mirror ``bff-openapi.yaml``)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

OrderStatus = Literal["new", "partially_shipped", "shipped", "delivered"]


class Money(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    amount: str = Field(pattern=r"^\d+(\.\d{1,2})?$")
    currency: str = Field(pattern=r"^[A-Z]{3}$")


class CatalogItem(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    product_id: UUID = Field(alias="productId")
    seller_id: UUID = Field(alias="sellerId")
    name: str
    price: Money
    available_quantity: int = Field(alias="availableQuantity", ge=0)


class CatalogPage(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    items: list[CatalogItem]
    page: int = Field(ge=1)
    page_size: int = Field(alias="pageSize", ge=1, le=100)
    total: int = Field(ge=0)


class Address(BaseModel):
    """``Address`` from ``bff-openapi.yaml`` / ``common.schema.json``."""

    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    country: str = Field(min_length=2, max_length=2)
    city: str = Field(min_length=1, max_length=128)
    street: str = Field(min_length=1, max_length=256)
    building: str = Field(min_length=1, max_length=32)
    apartment: str | None = Field(default=None, max_length=32)
    postal_code: str = Field(alias="postalCode", min_length=3, max_length=16)


class Recipient(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    name: str = Field(min_length=1, max_length=256)
    phone: str = Field(pattern=r"^\+?[0-9]{7,15}$")


class CreateOrderItem(BaseModel):
    """Client checkout item; price/seller are deliberately not accepted."""

    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    product_id: UUID = Field(alias="productId")
    quantity: int = Field(ge=1, le=1000)


class CreateOrderRequest(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    items: list[CreateOrderItem] = Field(min_length=1, max_length=100)
    delivery_address: Address = Field(alias="deliveryAddress")
    recipient: Recipient
    comment: str | None = Field(default=None, max_length=1000)


class OrderAccepted(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    order_id: UUID = Field(alias="orderId")
    status: Literal["new"] = "new"
    status_url: str = Field(alias="statusUrl")


class OrderItem(BaseModel):
    """``OrderItem`` from ``bff-openapi.yaml``."""

    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    product_id: UUID = Field(alias="productId")
    seller_id: UUID = Field(alias="sellerId")
    name: str
    quantity: int = Field(ge=1)
    unit_price: Money = Field(alias="unitPrice")
    shipped: bool


class Order(BaseModel):
    """``Order`` from ``bff-openapi.yaml``."""

    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    order_id: UUID = Field(alias="orderId")
    customer_id: UUID = Field(alias="customerId")
    status: OrderStatus
    items: list[OrderItem]
    total_amount: Money = Field(alias="totalAmount")
    delivery_address: Address = Field(alias="deliveryAddress")
    recipient: Recipient
    created_at: datetime = Field(alias="createdAt")
    shipped_at: datetime | None = Field(default=None, alias="shippedAt")
    delivered_at: datetime | None = Field(default=None, alias="deliveredAt")
    version: int = Field(ge=1)


class OrderPage(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    items: list[Order]
    page: int = Field(ge=1)
    page_size: int = Field(alias="pageSize", ge=1, le=100)
    total: int = Field(ge=0)


class OrderStatusSnapshot(BaseModel):
    """Response of ``GET /api/v1/orders/{orderId}/status`` (core read API)."""

    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    order_id: UUID = Field(alias="orderId")
    status: OrderStatus
    version: int = Field(ge=1)
    changed_at: datetime = Field(alias="changedAt")


class OrderStatusEvent(BaseModel):
    """SSE ``status`` frame payload (``bff-openapi.yaml`` ``OrderStatusEvent``)."""

    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    order_id: UUID = Field(alias="orderId")
    status: OrderStatus
    from_status: OrderStatus | None = Field(default=None, alias="fromStatus")
    changed_at: datetime = Field(alias="changedAt")
    version: int = Field(ge=1)


class OrderStatusChangedBy(BaseModel):
    """Optional ``changedBy`` object from the event schema."""

    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    role: Literal["customer", "seller", "courier", "system"]
    id: UUID | None = None


class OrderStatusChangedPayload(BaseModel):
    """Kafka payload of ``orders.events.order-status-changed.v1``."""

    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    order_id: UUID = Field(alias="orderId")
    from_status: OrderStatus = Field(alias="fromStatus")
    to_status: OrderStatus = Field(alias="toStatus")
    changed_at: datetime = Field(alias="changedAt")
    changed_by: OrderStatusChangedBy | None = Field(default=None, alias="changedBy")
    reason: str | None = Field(default=None, max_length=64)
    version: int = Field(ge=1)
