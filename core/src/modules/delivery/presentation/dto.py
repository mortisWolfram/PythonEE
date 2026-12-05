"""Inbound Kafka payload DTOs (wire format: camelCase)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from modules.delivery.domain.value_objects import Address, DeliveryItem, Recipient


class AddressPayloadDTO(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    country: str = Field(min_length=2, max_length=2)
    city: str = Field(min_length=1, max_length=128)
    street: str = Field(min_length=1, max_length=256)
    building: str = Field(min_length=1, max_length=32)
    apartment: str | None = Field(default=None, max_length=32)
    postal_code: str = Field(alias="postalCode", min_length=3, max_length=16)

    def to_value_object(self) -> Address:
        return Address(
            country=self.country,
            city=self.city,
            street=self.street,
            building=self.building,
            apartment=self.apartment,
            postal_code=self.postal_code,
        )


class RecipientPayloadDTO(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    name: str = Field(min_length=1, max_length=256)
    phone: str = Field(pattern=r"^\+?[0-9]{7,15}$")

    def to_value_object(self) -> Recipient:
        return Recipient(name=self.name, phone=self.phone)


class OrderPlacedItemPayloadDTO(BaseModel):
    """Delivery-relevant part of an order line.

    The contract item also carries ``sellerId``/``unitPrice``; they are
    intentionally ignored: the courier must not see prices and delivery
    does not care about sellers. ``extra="ignore"`` implements the drop and
    keeps the adapter compatible with the full ``orders`` event.
    """

    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="ignore")

    product_id: UUID = Field(alias="productId")
    name: str = Field(min_length=1, max_length=255)
    quantity: int = Field(ge=1)

    def to_value_object(self) -> DeliveryItem:
        return DeliveryItem(
            product_id=self.product_id,
            name=self.name,
            quantity=self.quantity,
        )


class OrderPlacedPayloadDTO(BaseModel):
    """``orders.events.order-placed.v1`` payload (unused fields are validated)."""

    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    order_id: UUID = Field(alias="orderId")
    customer_id: UUID = Field(alias="customerId")
    items: list[OrderPlacedItemPayloadDTO] = Field(min_length=1)
    total_amount: dict[str, Any] = Field(alias="totalAmount")
    placed_at: datetime = Field(alias="placedAt")
    delivery_address: AddressPayloadDTO = Field(alias="deliveryAddress")
    recipient: RecipientPayloadDTO
    comment: str | None = Field(default=None, max_length=1000)


class OrderShippedPayloadDTO(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    order_id: UUID = Field(alias="orderId")
    seller_id: UUID = Field(alias="sellerId")
    shipped_item_ids: list[UUID] = Field(alias="shippedItemIds", min_length=1)
    shipped_at: datetime = Field(alias="shippedAt")
    order_status: Literal["partially_shipped", "shipped"] = Field(alias="orderStatus")


class MarkDeliveredPayloadDTO(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    delivery_id: UUID = Field(alias="deliveryId")
    courier_id: UUID = Field(alias="courierId")
