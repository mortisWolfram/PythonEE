from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from modules.orders.domain.value_objects import DeliveryAddress, Recipient


class DeliveryAddressDTO(BaseModel):
    """``common.schema.json#/$defs/Address`` (wire format: camelCase)."""

    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    country: str = Field(min_length=2, max_length=2)
    city: str = Field(min_length=1, max_length=128)
    street: str = Field(min_length=1, max_length=256)
    building: str = Field(min_length=1, max_length=32)
    apartment: str | None = Field(default=None, max_length=32)
    postal_code: str = Field(alias="postalCode", min_length=3, max_length=16)

    def to_value_object(self) -> DeliveryAddress:
        return DeliveryAddress(
            country=self.country,
            city=self.city,
            street=self.street,
            building=self.building,
            apartment=self.apartment,
            postal_code=self.postal_code,
        )


class RecipientDTO(BaseModel):
    """``common.schema.json#/$defs/Recipient`` (wire format: camelCase)."""

    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    name: str = Field(min_length=1, max_length=256)
    phone: str = Field(pattern=r"^\+?[0-9]{7,15}$")

    def to_value_object(self) -> Recipient:
        return Recipient(name=self.name, phone=self.phone)


class CreateOrderItemDTO(BaseModel):
    """Item inside a ``orders.commands.create.v1`` payload.

    Wire format is camelCase; ``populate_by_name`` also accepts snake_case.
    Client-supplied price/seller fields are rejected by ``extra="forbid"``.
    """

    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    product_id: UUID = Field(alias="productId")
    quantity: int = Field(ge=1, le=1000)


class CreateOrderPayloadDTO(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    order_id: UUID = Field(alias="orderId")
    customer_id: UUID = Field(alias="customerId")
    items: list[CreateOrderItemDTO] = Field(min_length=1, max_length=100)
    delivery_address: DeliveryAddressDTO = Field(alias="deliveryAddress")
    recipient: RecipientDTO
    comment: str | None = Field(default=None, max_length=1000)


class ShipOrderPayloadDTO(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    order_id: UUID = Field(alias="orderId")
    seller_id: UUID = Field(alias="sellerId")


class DeliveryCompletedPayloadDTO(BaseModel):
    """``delivery.events.delivery-completed.v1`` payload (wire: camelCase)."""

    model_config = ConfigDict(frozen=True, populate_by_name=True, extra="forbid")

    delivery_id: UUID = Field(alias="deliveryId")
    order_id: UUID = Field(alias="orderId")
    courier_id: UUID = Field(alias="courierId")
    delivered_at: datetime = Field(alias="deliveredAt")
